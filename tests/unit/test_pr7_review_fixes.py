"""Regression tests for all 16 PR #7 code review findings (4 Critical + 12 High)."""

from __future__ import annotations

import asyncio
import http.server
import json
import os
import socket
import socketserver
import subprocess
import sys
import threading
import weakref
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import app as app_mod
from backend import paper_resolver, security
from backend.evals import grader
from backend.llm_provider import _PinnedIPAsyncTransport
from backend.orchestrator import phases as orch_phases
from backend.orchestrator.session import DeliberationSession
from backend.persistence import PersistenceStore
from backend.provers import sandbox as sb
from backend.provers.sympy_prover import run_sympy_check
from backend.pubsub import RedisPubSub
from backend.schemas import LLMConfig, PhaseId, Proposal, VerificationArtifact, WorldEvent
from backend.worker import (
    DeliberationJob,
    DeliberationWorker,
    InMemoryJobQueue,
    InMemorySessionLock,
    RedisJobQueue,
)

ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# #1 & #4 & #13: Worker queue atomicity, ack/requeue dedup, process_one error handling
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_pr7_4_redis_job_queue_enqueue_atomic_lua_and_rollback() -> None:
    # 1. With eval() available, enqueue uses Lua atomically.
    eval_calls: list[tuple[Any, ...]] = []

    class _LuaRedis:
        async def eval(self, *args: Any) -> int:
            eval_calls.append(args)
            return 1

    q = RedisJobQueue(client=_LuaRedis())
    job = DeliberationJob.create("sess_lua", owner_id="alice")
    await q.enqueue(job)
    assert len(eval_calls) == 1
    assert "SADD" in eval_calls[0][0] and "RPUSH" in eval_calls[0][0]

    # 2. Without eval(), rpush failure rolls back SADD via SREM.
    class _FailingRpushRedis:
        def __init__(self) -> None:
            self.sets: dict[str, set[str]] = {}

        async def sadd(self, key: str, val: str) -> int:
            s = self.sets.setdefault(key, set())
            if val in s:
                return 0
            s.add(val)
            return 1

        async def srem(self, key: str, val: str) -> int:
            self.sets.get(key, set()).discard(val)
            return 1

        async def rpush(self, _key: str, _val: str) -> int:
            raise RuntimeError("redis down")

    fake = _FailingRpushRedis()
    q2 = RedisJobQueue(client=fake)
    with pytest.raises(RuntimeError, match="redis down"):
        await q2.enqueue(DeliberationJob.create("sess_rb", owner_id="alice"))
    assert "sess_rb" not in fake.sets.get(RedisJobQueue.QUEUED_SET_KEY, set())


@pytest.mark.unit
async def test_pr7_13_ack_preserves_new_dedup_and_requeue_restores_set() -> None:
    class _FakeRedis:
        def __init__(self) -> None:
            self.lists: dict[str, list[str]] = {}
            self.sets: dict[str, set[str]] = {}

        async def sadd(self, key: str, val: str) -> int:
            s = self.sets.setdefault(key, set())
            if val in s:
                return 0
            s.add(val)
            return 1

        async def srem(self, key: str, val: str) -> int:
            self.sets.get(key, set()).discard(val)
            return 1

        async def rpush(self, key: str, val: str) -> int:
            self.lists.setdefault(key, []).append(val)
            return len(self.lists[key])

        async def blmove(self, first_list: str, second_list: str, timeout: int = 1, **_kw: Any) -> str | None:
            lst = self.lists.get(first_list, [])
            if not lst:
                return None
            item = lst.pop(0)
            self.lists.setdefault(second_list, []).append(item)
            return item

        async def lmove(self, first_list: str, second_list: str, **_kw: Any) -> str | None:
            lst = self.lists.get(first_list, [])
            if not lst:
                return None
            item = lst.pop()
            self.lists.setdefault(second_list, []).insert(0, item)
            return item

        async def lrem(self, key: str, _count: int, val: str) -> int:
            lst = self.lists.get(key, [])
            if val in lst:
                lst.remove(val)
                return 1
            return 0

    fake = _FakeRedis()
    q = RedisJobQueue(client=fake)
    j1 = DeliberationJob.create("sess_dedup", owner_id="alice")
    await q.enqueue(j1)
    dequeued = await q.dequeue(timeout_seconds=1.0)
    assert dequeued is not None
    # Enqueue a second job while j1 is still in flight
    j2 = DeliberationJob.create("sess_dedup", owner_id="alice")
    await q.enqueue(j2)
    assert "sess_dedup" in fake.sets[RedisJobQueue.QUEUED_SET_KEY]
    # Acking j1 must NOT strip j2's dedup entry
    await q.ack(dequeued)
    assert "sess_dedup" in fake.sets[RedisJobQueue.QUEUED_SET_KEY]

    # Requeueing inflight jobs restores QUEUED_SET_KEY
    d2 = await q.dequeue(timeout_seconds=1.0)
    assert d2 is not None
    assert "sess_dedup" not in fake.sets[RedisJobQueue.QUEUED_SET_KEY]
    moved = await q.requeue_inflight()
    assert moved == 1
    assert "sess_dedup" in fake.sets[RedisJobQueue.QUEUED_SET_KEY]


@pytest.mark.unit
async def test_pr7_13_process_one_does_not_ack_when_execute_raises(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{(tmp_path / 'worker_err.db').as_posix()}")
    try:
        q = InMemoryJobQueue()
        acked: list[str] = []

        async def _track_ack(job: DeliberationJob) -> None:
            acked.append(job.job_id)

        q.ack = _track_ack  # type: ignore[method-assign]
        worker = DeliberationWorker(
            store=store, queue=q, lock=InMemorySessionLock(), pace_seconds=0.0
        )

        async def _boom(_sid: str) -> str:
            raise RuntimeError("unexpected crash")

        worker.execute_session_job = _boom  # type: ignore[method-assign]
        await q.enqueue(DeliberationJob.create("sess_crash", owner_id="alice"))
        with pytest.raises(RuntimeError, match="unexpected crash"):
            await worker.process_one(timeout_seconds=0.1)
        assert acked == []
    finally:
        store.close()


# ---------------------------------------------------------------------------
# #2 & #15: Lock-loss persistence suppression & persistence epoch ordering
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_pr7_15_async_flush_does_not_overwrite_newer_sync_flush(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = PersistenceStore(f"sqlite:///{(tmp_path / 'epoch.db').as_posix()}")
    try:
        session = DeliberationSession(
            problem="Epoch test",
            scenario_key="custom",
            budget_per_agent=8,
            pace_seconds=0.0,
            store=store,
        )
        from backend.schemas import MCTSNodeCheckpoint

        # Seed epoch 1 state + node + ledger rows, then intercept asyncio.to_thread so a newer
        # sync flush (epoch 2) commits BEFORE epoch 1's _write_batch runs.
        session.failure_reason = "old_reason"
        old_node = MCTSNodeCheckpoint(
            node_id="N-P1",
            session_id=session.session_id,
            branch_label="P1",
            proposal_id="P1",
            author_id="theorist",
            author_name="Theory Chair",
            depth=1,
            visits=1,
            total_value=5.0,
            mean_value=5.0,
            prior_score=5.0,
            intrinsic_value=5.0,
        )
        session._pending_node_rows.append(store.node_row(old_node))
        session._pending_ledger_rows.append(
            (session.session_id, 1, "theorist", 1, 8, 7, 1, "phase1", "test", "openai", "gpt-4o", 0, 0, 0.0)
        )

        orig_to_thread = asyncio.to_thread
        ran_sync = False

        async def _intercept_to_thread(func: Any, *args: Any, **kwargs: Any) -> Any:
            nonlocal ran_sync
            if not ran_sync:
                ran_sync = True
                session.failure_reason = "newest_reason"
                new_node = old_node.model_copy(
                    update={"visits": 2, "total_value": 18.0, "mean_value": 9.0, "intrinsic_value": 9.0}
                )
                session._pending_node_rows.append(store.node_row(new_node))
                session._pending_ledger_rows.append(
                    (session.session_id, 1, "theorist", 1, 8, 7, 1, "phase1", "test", "openai", "gpt-4o", 100, 50, 0.02)
                )
                session._flush_persistence_sync()
            return await orig_to_thread(func, *args, **kwargs)

        monkeypatch.setattr(asyncio, "to_thread", _intercept_to_thread)
        await session._flush_persistence()

        assert ran_sync is True
        assert session._committed_persist_epoch >= 2
        rec = store.load_session_record(session.session_id)
        assert rec is not None and rec["state"]["failure_reason"] == "newest_reason"
        nodes = store.load_mcts_nodes(session.session_id)
        nodes_by_id = {n.node_id: n for n in nodes}
        assert "N-P1" in nodes_by_id
        assert nodes_by_id["N-P1"].visits == 2 and nodes_by_id["N-P1"].mean_value == 9.0
        with store._connect() as conn:
            row = conn.execute(
                "SELECT prompt_tokens, completion_tokens FROM vpi_budget_ledger WHERE session_id = ? AND ledger_seq = 1",
                (session.session_id,),
            ).fetchone()
            assert row is not None and tuple(row) == (100, 50)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# #3: Pub/Sub listener teardown identity guard
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_pr7_3_pubsub_listener_teardown_does_not_pop_replacement_task() -> None:
    subscribed_ev = asyncio.Event()
    release_cleanup = asyncio.Event()

    class _FakePubSubClient:
        async def subscribe(self, _channel: str) -> None:
            subscribed_ev.set()

        async def listen(self) -> Any:
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                await release_cleanup.wait()
                raise
            yield {}  # pragma: no cover

        async def unsubscribe(self, _channel: str) -> None:
            return None

        async def aclose(self) -> None:
            return None

    class _FakeRedis:
        def pubsub(self) -> _FakePubSubClient:
            return _FakePubSubClient()

    fake_redis = _FakeRedis()
    ps = RedisPubSub("redis://unused", client=fake_redis)
    ps._listen_client = fake_redis
    ps._fanout.add("s1", 8)
    old_ready = asyncio.Event()
    ps._listener_ready["s1"] = old_ready
    old_task = asyncio.create_task(ps._listen("s1", old_ready))
    ps._listeners["s1"] = old_task
    await asyncio.wait_for(subscribed_ev.wait(), timeout=2.0)

    # Cancel old_task while a new client registers a replacement listener for "s1"
    old_task.cancel()
    new_ready = asyncio.Event()
    replacement_task = asyncio.create_task(asyncio.sleep(30))
    ps._listeners["s1"] = replacement_task
    ps._listener_ready["s1"] = new_ready
    try:
        release_cleanup.set()
        await asyncio.gather(old_task, return_exceptions=True)
        assert ps._listeners.get("s1") is replacement_task
        assert ps._listener_ready.get("s1") is new_ready
    finally:
        replacement_task.cancel()
        await asyncio.gather(replacement_task, return_exceptions=True)


# ---------------------------------------------------------------------------
# #5: Python sandbox assertion bypasses & protected exception bindings
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pr7_5_sandbox_blocks_finally_jumps_and_protected_exception_rebindings() -> None:
    # Bypass A1: finally: break / return / continue rejected by AST
    for code in (
        "for _ in [1]:\n    try:\n        assert 1 == 2\n    finally:\n        break\n",
        "def f():\n    try:\n        assert 1 == 2\n    finally:\n        return\nf()\n",
        "for _ in [1]:\n    try:\n        assert 1 == 2\n    finally:\n        continue\n",
    ):
        with pytest.raises(sb.UnsafeVerificationCodeError, match="finally"):
            sb.validate_verification_ast(code, require_assertion=True)

    # Bypass A2: assert expr that raises caught ValueError must NOT count as executed assertion
    bypass_code = (
        "def boom():\n    raise ValueError('x')\n"
        "try:\n    assert boom()\nexcept ValueError:\n    pass\n"
    )
    res = run_sympy_check(bypass_code)
    assert res.status == "FAILED"

    # Bypass B: rebinding ValueError via def, class, arg, except as, import as, match
    for bad_bind in (
        "def ValueError(): pass\nassert True\n",
        "class ValueError: pass\nassert True\n",
        "def f(ValueError): pass\nassert True\n",
        "try:\n    int('x')\nexcept TypeError as ValueError:\n    pass\nassert True\n",
        "import math as ValueError\nassert True\n",
        "match 1:\n    case ValueError:\n        pass\nassert True\n",
    ):
        with pytest.raises(sb.UnsafeVerificationCodeError, match="Rebinding built-in exception"):
            sb.validate_verification_ast(bad_bind, require_assertion=True)


# ---------------------------------------------------------------------------
# #6 & #9: BodySizeLimitMiddleware 413 subclass & TrustedHostGuard IPv6 / fail-closed
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_pr7_6_body_size_error_is_http_413_and_checks_duplicate_content_length() -> None:
    err = security._PayloadTooLargeError()
    assert isinstance(err, StarletteHTTPException)
    assert err.status_code == 413

    sent: list[dict[str, Any]] = []

    async def _dummy_app(_scope: Any, _receive: Any, _send: Any) -> None:
        return None

    mw = security.BodySizeLimitMiddleware(_dummy_app, max_bytes=100)
    scope = {
        "type": "http",
        "headers": [(b"content-length", b"10"), (b"content-length", b"500")],
    }

    async def _recv() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    await mw(scope, _recv, _send)
    assert sent and sent[0]["status"] == 413


@pytest.mark.unit
async def test_pr7_9_allowed_hosts_keeps_bare_ipv6_and_fails_closed_on_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_ALLOWED_HOSTS", "localhost,127.0.0.1,::1")
    assert security.configured_allowed_hosts() == ["localhost", "127.0.0.1", "::1"]

    # Non-empty unparseable VPI_ALLOWED_HOSTS must fail closed even when auth is configured
    monkeypatch.setenv("VPI_API_TOKEN", "secret-token")
    monkeypatch.setenv("VPI_ALLOWED_HOSTS", "bad/host,also@bad")
    sent: list[dict[str, Any]] = []

    async def _dummy_app(_scope: Any, _receive: Any, _send: Any) -> None:
        sent.append({"status": 200})

    mw = security.TrustedHostGuardMiddleware(_dummy_app)
    scope = {"type": "http", "headers": [(b"host", b"evil.example")]}

    async def _recv() -> dict[str, Any]:
        return {"type": "http.request", "body": b""}

    async def _send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    await mw(scope, _recv, _send)
    assert sent and sent[0]["status"] == 400


# ---------------------------------------------------------------------------
# #7: DNS pinning restores request.url and _safe_fetch returns real hostname
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_pr7_7_pinned_transport_restores_url_and_safe_fetch_keeps_hostname(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.llm_provider import _PINNED_DIAL_TARGET, _PinnedIPNetworkBackend

    transport = _PinnedIPAsyncTransport()
    dialed_hosts: list[str] = []

    class _FakeInnerBackend:
        async def connect_tcp(self, host: str, port: int, **_kw: Any) -> Any:
            dialed_hosts.append(f"{host}:{port}")
            return object()

        async def connect_unix_socket(self, path: str, **_kw: Any) -> Any:
            return object()

        async def sleep(self, seconds: float) -> None:
            return None

    backend = _PinnedIPNetworkBackend(_FakeInnerBackend())  # type: ignore[arg-type]
    seen_urls: list[str] = []

    async def _fake_super_handle(self: Any, request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        await backend.connect_tcp(request.url.host, request.url.port or 443)
        return httpx.Response(200, text="ok", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _fake_super_handle)
    req = httpx.Request(
        "GET",
        "https://arxiv.org/abs/2401.00001",
        extensions={"vpi_pinned_ip": "93.184.216.34"},
    )
    await transport.handle_async_request(req)
    assert seen_urls == ["https://arxiv.org/abs/2401.00001"]
    assert dialed_hosts == ["93.184.216.34:443"]
    assert str(req.url) == "https://arxiv.org/abs/2401.00001"
    assert _PINNED_DIAL_TARGET.get() is None

    # Also verify _safe_fetch returns `current` (hostname), not mutated resp.url
    monkeypatch.setattr(paper_resolver, "_assert_public_host", AsyncMock(return_value=["93.184.216.34"]))

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        ip_req = httpx.Request("GET", "https://93.184.216.34/abs/2401.00001")
        return httpx.Response(200, text="<html>hello</html>", request=ip_req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_handler)) as client:
        _body, final_url = await paper_resolver._safe_fetch(
            "https://arxiv.org/abs/2401.00001", http_client=client
        )
    assert final_url == "https://arxiv.org/abs/2401.00001"


# ---------------------------------------------------------------------------
# #8: K8s --liveness skips closed main port 8091 during drain
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pr7_8_liveness_probe_succeeds_when_main_port_is_closed() -> None:
    class _LiveHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"alive"}')

        def log_message(self, _fmt: str, *_args: Any) -> None:
            return

    # Find a guaranteed-closed port for main_port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_main_port = s.getsockname()[1]

    with socketserver.TCPServer(("127.0.0.1", 0), _LiveHandler) as httpd:
        health_port = httpd.server_address[1]
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            env = {
                **os.environ,
                "VPI_SANDBOX_HEALTH_PORT": str(health_port),
                "VPI_SANDBOX_PORT": str(closed_main_port),
            }
            live_proc = subprocess.run(
                [sys.executable, "-m", "sandbox_service", "--liveness"],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert live_proc.returncode == 0, live_proc.stderr

            ready_proc = subprocess.run(
                [sys.executable, "-m", "sandbox_service", "--readiness"],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert ready_proc.returncode == 1
        finally:
            httpd.shutdown()


# ---------------------------------------------------------------------------
# #10: Phase 3 posts BOTH Round-1 critiques for a reviewer with 2 planned pairs
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_pr7_10_phase3_posts_all_planned_critiques_for_same_reviewer(tmp_path: Path) -> None:
    session = DeliberationSession(
        problem="Test k-string",
        scenario_key="qcd_k_string",
        budget_per_agent=10,
        pace_seconds=0.0,
    )
    await orch_phases.run_phase1_grounding_and_brainstorm(session)
    planned_r1 = orch_phases.plan_debate_pairs(session, 1)
    pauli_r1 = [p for p in planned_r1 if p[0] == "referee"]
    assert len(pauli_r1) == 2

    await orch_phases.run_phase3_adversarial_debate(session)
    posted_pauli_r1 = [
        c for c in session.critiques if c.reviewer_id == "referee" and c.round_number == 1
    ]
    assert len(posted_pauli_r1) == 2


# ---------------------------------------------------------------------------
# #11: Grader complex128 preservation, bool_ rejection & srepr exports
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pr7_11_grader_complex128_and_srepr_exports() -> None:
    script = grader.build_candidate_extract_script("RESULT_EXPR = 1 + 2j", "__M__:")
    sb.validate_verification_ast(script, require_assertion=False)
    assert "'np.True_', 'np.False_'" in script
    assert "_vpi_ext_c = complex(_vpi_ext_res)" in script
    assert "print('\\n' + '__M__:'" in script

    # Verify srepr validation + Step-2 import generation for Equality and Piecewise
    eq_script = grader.build_isolated_oracle_script(
        "srepr", "Equality(Symbol('x'), Integer(1))", "assert RESULT_EXPR == RESULT_EXPR", "__PASS__"
    )
    assert "from sympy import Equality, Integer, Symbol" in eq_script

    pw_script = grader.build_isolated_oracle_script(
        "srepr",
        "Piecewise(ExprCondPair(Symbol('x'), StrictGreaterThan(Symbol('x'), Integer(0))), ExprCondPair(Integer(0), true))",
        "assert RESULT_EXPR == RESULT_EXPR",
        "__PASS__",
    )
    assert "from sympy.functions.elementary.piecewise import ExprCondPair" in pw_script
    assert "StrictGreaterThan" in pw_script and "true" in pw_script

    # Unexported singleton names removed
    assert "Half" not in grader._ALLOWED_SREPR_NAMES
    assert "Pi" not in grader._ALLOWED_SREPR_NAMES


# ---------------------------------------------------------------------------
# #12 & #16: Dockerfile.sandbox TARGETARCH/dnf & main.js startNewSession SSE close order
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_pr7_12_and_16_dockerfile_and_frontend_sse_close_order() -> None:
    df_sb = (ROOT / "docker" / "Dockerfile.sandbox").read_text(encoding="utf-8")
    assert "ARG TARGETARCH" in df_sb
    assert "aarch64-unknown-linux-gnu" in df_sb
    assert "command -v dnf || command -v microdnf" in df_sb

    main_js = (ROOT / "static" / "js" / "main.js").read_text(encoding="utf-8")
    start_fn = main_js.split("async function startNewSession()", 1)[1].split(
        "\nfunction resetSessionUI", 1
    )[0]
    assert start_fn.index("if (!resp.ok)") < start_fn.index("state.eventSource.close()")


# ---------------------------------------------------------------------------
# #14: WeakValueDictionary _HYDRATION_LOCKS, client-key inline resume, SSE truncated handling
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pr7_14_hydration_locks_weak_and_missing_creds_client_key_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert isinstance(app_mod._HYDRATION_LOCKS, weakref.WeakValueDictionary)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfgs = {"theorist": LLMConfig(provider="openai", model="gpt-4o", api_key="sk-client")}
    assert app_mod._missing_server_credentials(cfgs, ignore_client_keys=True) == ["OPENAI_API_KEY"]
    assert app_mod._missing_server_credentials(cfgs, ignore_client_keys=False) == []


@pytest.mark.unit
async def test_pr7_14_pubsub_sse_never_yields_raw_truncated_placeholder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = PersistenceStore(f"sqlite:///{(tmp_path / 'sse_trunc.db').as_posix()}")
    try:
        q: asyncio.Queue[WorldEvent | None] = asyncio.Queue()
        trunc_ev = WorldEvent(
            seq=2,
            event_type="proposal_posted",
            phase=PhaseId.GROUNDING_BRAINSTORM,
            generation=1,
            payload={"truncated": True},
        )
        await q.put(trunc_ev)
        await q.put(None)

        class _FakePubSub:
            async def subscribe(self, _sid: str) -> asyncio.Queue[WorldEvent | None]:
                return q

            async def unsubscribe(self, _sid: str, _q: Any) -> None:
                return None

            def publish_sync(self, _sid: str, _ev: WorldEvent) -> None:
                return None

        monkeypatch.setattr(app_mod, "STORE", store)
        monkeypatch.setattr(app_mod, "EVENT_PUBSUB", _FakePubSub())
        sess = DeliberationSession(
            problem="SSE trunc test",
            scenario_key="custom",
            budget_per_agent=8,
            pace_seconds=0.0,
            store=store,
        )
        monkeypatch.setitem(app_mod.SESSIONS, sess.session_id, sess)

        fake_req = type("_Req", (), {"headers": {}, "is_disconnected": AsyncMock(return_value=False)})()
        principal = security.Principal(user_id=sess.owner_id, role="admin")
        resp = await app_mod.stream_session_events(sess.session_id, fake_req, principal, after_seq=0)  # type: ignore[arg-type]
        chunks = [c async for c in resp.body_iterator]
        assert not any('"truncated": true' in str(c) for c in chunks)
        app_mod.SESSIONS.pop(sess.session_id, None)
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Follow-up Review (#3–#20) Regression Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pr7_followup_3_openai_compatible_creds_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_COMPATIBLE_API_KEY", raising=False)
    cfgs = {
        "theorist": LLMConfig(
            provider="openai_compatible",
            model="local-llm",
            base_url="https://api.example.com/v1",
            api_key="",
        )
    }
    assert app_mod._missing_server_credentials(cfgs, include_openai_compatible=False) == []
    assert app_mod._missing_server_credentials(cfgs, include_openai_compatible=True) == [
        "OPENAI_COMPATIBLE_API_KEY"
    ]


@pytest.mark.unit
def test_pr7_followup_5_approve_spec_respects_failed_report_final_verification() -> None:
    from backend.orchestrator.constraint_spec import PhysicsConstraintSpec
    from backend.schemas import (
        DualFormatReport,
        Proposal,
        VerificationArtifact,
    )

    session = DeliberationSession(
        problem="Spec approval test",
        scenario_key="custom",
        budget_per_agent=8,
        pace_seconds=0.0,
    )
    session.phase = PhaseId.COMPLETED
    session.generation = 2
    session.constraint_spec = PhysicsConstraintSpec(
        target_quantity="E",
        approved_by_user=False,
    )
    prop = Proposal(
        proposal_id="P1",
        title="Winner",
        author_id="theorist",
        author_name="Theory Chair",
        physical_regime="test",
        assumptions=["a"],
        core_ansatz_latex="E = mc^2",
        steps=[],
        limiting_cases=["v -> 0"],
        falsifiable_prediction="test",
        generation=2,
        average_score=9.5,
        verification=VerificationArtifact(
            code="assert True",
            status="VERIFIED",
            spec_checks_passed=1,
            spec_checks_total=1,
        ),
    )
    session.proposals = [prop]
    session.winning_proposal_id = "P1"
    session.report = DualFormatReport(
        title="Final",
        winning_proposal_id="P1",
        final_verification_subject="P1",
        contributors=["Theory Chair"],
        generations_completed=2,
        total_llm_calls_used=1,
        ste100_plain_english_markdown="ok",
        technical_paper_markdown="ok",
        final_verification=VerificationArtifact(
            code="assert False",
            status="FAILED",
            spec_checks_passed=0,
            spec_checks_total=1,
        ),
        is_incomplete=False,
    )
    session.approve_constraint_spec()
    assert session.converged is False
    assert session.convergence_status == "NOT_CONVERGED"


@pytest.mark.unit
def test_pr7_followup_6_triangulation_isolates_candidate_star_imports() -> None:
    from backend.orchestrator.triangulation import _build_candidate_extract_script

    script_a = _build_candidate_extract_script(
        "from sympy import *\nRESULT_EXPR = sin(Symbol('x'))",
        "__MA__:",
    )
    script_b = _build_candidate_extract_script(
        "from math import *\nRESULT_EXPR = sin(1.0)",
        "__MB__:",
    )
    assert "from sympy import *" in script_a
    assert "from math import *" not in script_a
    assert "from math import *" in script_b
    assert "from sympy import *" not in script_b


@pytest.mark.unit
def test_pr7_followup_7_and_17_llm_nested_block_and_gpt5_and_delimited_retry() -> None:
    from backend import llm_provider as lp

    # #17: Nested unclosed opening marker inside block body raises LLMOutputParseError
    bad_nested = (
        '{"title": "T"}\n'
        "<<<BLOCK:sympy_code>>>\nx = 1\n<<<BLOCK:sympy_code>>>\ny = 2\n<<<END_BLOCK:sympy_code>>>"
    )
    with pytest.raises(lp.LLMOutputParseError, match="nested or unclosed"):
        lp.parse_delimited_response(bad_nested, ("sympy_code",))

    # #7: Check gpt-5 handling and delimited truncation hint in source
    src = (
        ROOT
        / "packages"
        / "agentic-science-core"
        / "src"
        / "agentic_science_core"
        / "llm_provider.py"
    ).read_text(encoding="utf-8")
    assert 'r"^gpt-5(?:$|[.-])"' in src
    assert "truncated at the token limit before finishing" in src
    assert "max(env_base, prof_base)" in src


@pytest.mark.unit
def test_pr7_followup_8_10_15_16_provers_and_logging() -> None:
    import logging

    from backend import logging_config
    from backend.provers import cadabra_prover, lean4_prover

    # #8: _native_env sets TMPDIR
    env = sb._native_env("/usr/bin/lean", home_dir="/tmp/vpi-home")
    assert env["TMPDIR"] == "/tmp/vpi-home"

    # #10: Cadabra primed indices preserved and unmatched single quote resets at newline
    cdb = "{a, a', b}::Indices.\nR_{a' b}::Symmetric.\n# comment\nbianchi_ym_cyclic_check()\n"
    stripped = cadabra_prover._strip_cadabra_comments_and_strings(cdb)
    assert "a'" in stripped
    assert "bianchi_ym_cyclic_check()" in stripped

    # #15: _RedactingFilter handles parameterized logs containing secret key names without crashing
    filt = logging_config._RedactingFilter()
    rec = logging.LogRecord("vpi.test", logging.WARNING, __file__, 1, "x-sandbox-token=%s", ("supersecret123",), None)
    assert filt.filter(rec) is True
    assert "supersecret123" not in rec.getMessage()
    assert rec.args is None

    # #16: user variable `testing = 42` allowed, `np.testing` blocked, Lean `attribute [init]` blocked
    sb.validate_verification_ast("testing = 42\nassert testing == 42\n", require_assertion=True)
    with pytest.raises(sb.UnsafeVerificationCodeError):
        sb.validate_verification_ast("import numpy as np\nnp.testing\nassert True\n", require_assertion=True)
    with pytest.raises(sb.UnsafeVerificationCodeError):
        lean4_prover.validate_lean4_code("attribute [init] foo\ntheorem t : True := trivial\n")
    assert '("sympy.interactive.printing", ("init_printing", "preview"))' in sb._SANDBOX_RUNNER


@pytest.mark.static
def test_pr7_followup_11_12_13_19_20_frontend_nginx_and_docs() -> None:
    state_js = (ROOT / "static" / "js" / "state.js").read_text(encoding="utf-8")
    main_js = (ROOT / "static" / "js" / "main.js").read_text(encoding="utf-8")
    map_js = (ROOT / "static" / "js" / "map.js").read_text(encoding="utf-8")
    api_js = (ROOT / "static" / "js" / "api.js").read_text(encoding="utf-8")
    nginx_conf = (ROOT / "nginx.conf").read_text(encoding="utf-8")
    env_ex = (ROOT / ".env.example").read_text(encoding="utf-8")
    k8s_doc = (ROOT / "docs" / "KUBERNETES.md").read_text(encoding="utf-8")
    dep_doc = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")

    # #11: backtick extraction before math & trailing sentinel delimiter
    assert "const codeSpans = [];" in state_js
    assert "${sentinel}M${idx}_" in state_js

    # #12: stepNextPhase targetSessionId guard, Math.max lastEventSeq, map.js escapeHtml
    assert "const targetSessionId = state.sessionId;" in main_js
    assert "Math.max(state.lastEventSeq || 0, Number(snap.last_event_seq || 0))" in main_js
    assert "${escapeHtml(formatZoneName(ag.current_zone))}" in map_js

    # #19: api.js deduplicated initAuthControls & re-hides signout-btn
    assert "if (ok) await initAuthControls();" in api_js
    assert 'btn.classList.add("hidden");' in api_js

    # #13: nginx case-insensitive quoted map, 900s advance timeout, no limit_req on SSE, .env.example note
    assert "'~*^(localhost|127\\.0\\.0\\.1|\\[::1\\])(:[0-9]{1,5})?$'" in nginx_conf
    assert "location ~ ^/api/sessions/[^/]+/(advance|mcts-rollout|fork)$" in nginx_conf
    assert "proxy_read_timeout 900s;" in nginx_conf
    sse_section = nginx_conf.split("location ~ ^/api/sessions/[^/]+/events$", 1)[1].split("}", 1)[0]
    assert "limit_req" not in sse_section
    assert "docker-compose.yml" in env_ex

    # #20: docs synced
    assert "python:3.11-slim" in k8s_doc
    assert "requeue_inflight(lock=lock)" in k8s_doc
    assert "$vpi_host_allowed" in dep_doc


# ---------------------------------------------------------------------------
# Round-3 Review Regression Tests
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_pr7_round3_infra_dockerfile_compose_k8s_and_migration() -> None:
    from backend import persistence

    df_sb = (ROOT / "docker" / "Dockerfile.sandbox").read_text(encoding="utf-8")
    assert "\nARG TARGETARCH\n" in df_sb
    assert "ARG TARGETARCH=amd64" not in df_sb

    compose = (ROOT / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "VPI_ALLOWED_HOSTS: ${VPI_ALLOWED_HOSTS:-}" in compose

    k8s_doc = (ROOT / "docs" / "KUBERNETES.md").read_text(encoding="utf-8")
    assert 'VPI_TRUSTED_PROXIES: "10.128.0.0/14"' in k8s_doc

    arch_doc = (ROOT / "docs" / "ARCHITECTURE.md").read_text(encoding="utf-8")
    assert "016_mcts_intrinsic_value.sql" in arch_doc

    mig16 = (ROOT / "migrations" / "016_mcts_intrinsic_value.sql").read_text(encoding="utf-8").strip()
    assert "DOUBLE PRECISION" in mig16
    assert persistence._FALLBACK_MCTS_INTRINSIC_VALUE_DDL.strip() == mig16


@pytest.mark.unit
def test_pr7_round3_sandbox_safe_dunder_assert_soundness_and_secret_dirs(tmp_path: Path) -> None:
    # Safe dunder methods like __init__ are allowed while forbidden dunders remain blocked
    sb.validate_verification_ast(
        "class Vec:\n    def __init__(self, x):\n        self.x = x\nassert Vec(3).x == 3\n",
        require_assertion=True,
    )
    with pytest.raises(sb.UnsafeVerificationCodeError):
        sb.validate_verification_ast(
            "class S:\n    def __exit__(self, *a):\n        return True\nassert 2 + 2 == 4\n",
            require_assertion=True,
        )

    # Swallowing failed assert via finally: raise ValueError(...) must FAIL at runtime
    swallow_code = (
        "x = 1\nassert x == 1\ntry:\n    try:\n        assert x == 999\n"
        "    finally:\n        raise ValueError('swallow')\nexcept ValueError:\n    pass\n"
    )
    res_swallow = run_sympy_check(swallow_code)
    assert res_swallow.status == "FAILED"

    # Trivial `assert True` must not satisfy runtime assertion counter when real assert is skipped
    trivial_bypass = "flag = 0\nif flag:\n    assert 1 == 2\nassert True\n"
    res_trivial = run_sympy_check(trivial_bypass)
    assert res_trivial.status == "FAILED"

    # Registered secret mount dirs survive env var pop
    custom_dir = tmp_path / "custom_secrets"
    custom_dir.mkdir()
    sb.register_secret_mount_dir(custom_dir)
    try:
        dirs = sb._secret_mount_dirs()
        assert os.path.realpath(str(custom_dir)) in dirs
    finally:
        sb._EXTRA_SECRET_MOUNT_DIRS.discard(str(custom_dir))


@pytest.mark.unit
def test_pr7_round3_cadabra_lean4_logging_latex_and_paper_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend import latex_extractor, logging_config
    from backend.provers import cadabra_prover, lean4_prover

    # Cadabra: prefixed strings stripped, triple-primed indices preserved
    with pytest.raises(sb.UnsafeVerificationCodeError):
        cadabra_prover.validate_cadabra_code("x = r'assert_zero(x)'\n")
    stripped = cadabra_prover._strip_cadabra_comments_and_strings("a''' + b\ncanonicalise(ex)\n")
    assert "a'''" in stripped and "canonicalise(ex)" in stripped

    # Lean4: namespaced and dotted theorems qualified for #print axioms
    lean_src = "namespace Physics\ntheorem energy_pos : True := trivial\nend Physics\nlemma Foo.bar : True := trivial\n"
    assert lean4_prover._extract_qualified_lean_decls(lean_src) == ["Physics.energy_pos", "Foo.bar"]

    # Logging: handler filter redacts child backend.* logger records
    pkg = logging_config.configure_logging(force=True)
    assert any(
        any(isinstance(f, logging_config._RedactingFilter) for f in h.filters)
        for h in pkg.handlers
    )

    # latex_extractor: corrupt gzip raising zlib.error converts to LatexExtractionError
    corrupt_gz = b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03" + b"\xff" * 8
    with pytest.raises(latex_extractor.LatexExtractionError):
        latex_extractor.extract_tex_from_archive_bytes(corrupt_gz)


@pytest.mark.unit
async def test_pr7_round3_paper_resolver_invalid_charset_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(paper_resolver, "_assert_public_host", AsyncMock(return_value=["93.184.216.34"]))

    def _handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"<html>ok</html>",
            headers={"Content-Type": "text/html; charset=nonexistent-encoding-xyz"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        body, final_url = await paper_resolver._safe_fetch(
            "https://arxiv.org/abs/2401.00001", http_client=client
        )
    assert "ok" in body
    assert final_url == "https://arxiv.org/abs/2401.00001"


@pytest.mark.unit
async def test_pr7_round3_anthropic_legacy_ceiling_and_gpt5_params(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from backend.budget import BudgetGuard
    from backend.llm_provider import (
        BudgetedLLMClient,
        LLMResponseTruncatedError,
        _get_call_options,
    )

    # Legacy Anthropic model (thinking_mode == "none") must NOT exceed 8192 on truncation retry
    monkeypatch.setenv("VPI_ANTHROPIC_MAX_TOKENS", "16384")
    seen_overrides: list[int | None] = []
    guard = BudgetGuard(agent_ids=["theorist"], max_calls_per_agent=5)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="anthropic", model="claude-3-5-sonnet-20241022", api_key="sk-ant-test"),
        budget_guard=guard,
        agent_ids=["theorist"],
    )

    async def _fake_dispatch(_cfg: LLMConfig, _sys: str, _usr: str) -> str:
        seen_overrides.append(_get_call_options().max_tokens_override)
        if len(seen_overrides) == 1:
            raise LLMResponseTruncatedError("truncated")
        return json.dumps({"ok": True})

    monkeypatch.setattr(client, "_dispatch_with_retry", _fake_dispatch)
    res = await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="role",
        phase="phase1",
        generation=1,
        purpose="test",
        user_prompt="prompt",
        fallback_payload={},
    )
    assert res.fallback_reason is None
    assert seen_overrides == [None, 8192]

    # gpt-5 sends max_completion_tokens and omits temperature
    captured_bodies: list[dict[str, Any]] = []

    def _openai_handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}]})

    guard2 = BudgetGuard(agent_ids=["theorist"], max_calls_per_agent=5)
    client2 = BudgetedLLMClient(
        config=LLMConfig(provider="openai", model="gpt-5", api_key="sk-test"),
        budget_guard=guard2,
        agent_ids=["theorist"],
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_openai_handler)) as mock_http:
        monkeypatch.setattr(client2, "_client", lambda: mock_http)
        res2 = await client2.call_agent_json_ex(
            agent_id="theorist",
            agent_Role_prompt="role",
            phase="phase1",
            generation=1,
            purpose="test",
            user_prompt="prompt",
            fallback_payload={},
        )
    assert res2.fallback_reason is None
    assert captured_bodies and "temperature" not in captured_bodies[0]
    assert captured_bodies[0]["messages"][0]["role"] == "developer"


@pytest.mark.unit
def test_pr7_round3_grader_numpy2_scalars_and_sympy_matrix() -> None:
    # NumPy 2.x np.float64 / np.complex128 and sympy.Matrix must pass AST validation and extract cleanly
    for code, expected_kind in (
        ("import numpy as np\nRESULT_EXPR = np.float64(3.25)\n", "float"),
        ("import numpy as np\nRESULT_EXPR = np.complex128(1.5 - 2.5j)\n", "complex"),
        ("import sympy as sp\nRESULT_EXPR = sp.Matrix([[1, 2], [3, 4]])\n", "srepr"),
    ):
        marker = "__VPI_TEST_M__"
        script = grader.build_candidate_extract_script(code, marker)
        sb.validate_verification_ast(script, require_assertion=False)
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert proc.returncode == 0, f"{expected_kind} failed: {proc.stderr}"
        extracted = grader._parse_extracted_result(proc.stdout, marker)
        assert extracted is not None
        kind, payload = extracted
        assert kind == expected_kind
        if kind == "float":
            assert float(payload) == pytest.approx(3.25)
        elif kind == "complex":
            assert complex(payload) == complex(1.5, -2.5)
        elif kind == "srepr":
            grader._validate_srepr_expr(payload)


@pytest.mark.unit
def test_pr7_round3_security_multi_header_forwarded_takes_rightmost(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from starlette.requests import Request

    monkeypatch.setenv("VPI_TRUSTED_PROXIES", "172.28.0.10/32")
    scope = {
        "type": "http",
        "method": "GET",
        "scheme": "http",
        "path": "/",
        "query_string": b"",
        "client": ("172.28.0.10", 12345),
        "headers": [
            (b"x-forwarded-for", b"198.51.100.1"),
            (b"x-forwarded-for", b"203.0.113.99"),
            (b"x-forwarded-proto", b"http"),
            (b"x-forwarded-proto", b"https"),
        ],
    }
    req = Request(scope)
    assert security.extract_client_ip(req) == "203.0.113.99"
    assert security.effective_request_scheme(req) == "https"


@pytest.mark.unit
async def test_pr7_round3_pubsub_subscribe_cleans_up_on_cancelled_error() -> None:
    class _StallingPubSub:
        async def subscribe(self, _channel: str) -> None:
            await asyncio.sleep(30)

        async def listen(self) -> Any:
            yield {}  # pragma: no cover

        async def unsubscribe(self, _channel: str) -> None:
            return None

        async def aclose(self) -> None:
            return None

    class _FakeRedis:
        def pubsub(self) -> _StallingPubSub:
            return _StallingPubSub()

        async def aclose(self) -> None:
            return None

    fake_redis = _FakeRedis()
    ps = RedisPubSub("redis://unused", client=fake_redis)
    ps._listen_client = fake_redis
    sub_task = asyncio.create_task(ps.subscribe("sess_cancel"))
    await asyncio.sleep(0.05)
    sub_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await sub_task
    assert ps._fanout.has("sess_cancel") is False
    assert "sess_cancel" not in ps._listeners
    await ps.close()


@pytest.mark.unit
def test_pr7_round3_sandbox_service_max_requests_one_never_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sandbox_service import server as sb_srv

    monkeypatch.setenv("VPI_ENV", "development")
    monkeypatch.setenv("VPI_SANDBOX_MAX_REQUESTS", "1")
    monkeypatch.delenv("VPI_SANDBOX_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("VPI_SANDBOX_AUTH_TOKEN_FILE", raising=False)
    monkeypatch.delenv("VPI_VERIFIER_MODE", raising=False)
    monkeypatch.setattr(sb_srv, "_MAX_REQUESTS_THRESHOLD", sb_srv._MAX_REQUESTS_THRESHOLD)
    monkeypatch.setattr(sb_srv, "_AUTH_TOKEN", sb_srv._AUTH_TOKEN)
    monkeypatch.setattr(sb_srv, "_TOTAL_REQUESTS", sb_srv._TOTAL_REQUESTS)
    monkeypatch.setattr(sb_srv, "_DRAINING", sb_srv._DRAINING)
    monkeypatch.setattr(sb_srv.random, "uniform", lambda _a, _b: 0.9)
    try:
        sb_srv._init_security_and_auth()
        assert sb_srv._MAX_REQUESTS_THRESHOLD == 1
    finally:
        sb.mark_sandbox_server_process(False)


@pytest.mark.unit
async def test_pr7_round3_phase4_revote_gen1_children_and_phase5_preserves_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    from backend.schemas import Proposal, RubricVote, VerificationArtifact

    # 1. Phase 4 re-voting when max_generations == 1 must still vote on new Gen-1 children
    session = DeliberationSession(
        problem="Gen-1 revote test",
        scenario_key="custom",
        budget_per_agent=8,
        max_generations=1,
        pace_seconds=0.0,
    )
    p1 = Proposal(
        proposal_id="P1",
        title="Orig",
        author_id="theorist",
        author_name="Theory Chair",
        physical_regime="r",
        assumptions=["a"],
        core_ansatz_latex="x=1",
        steps=[],
        limiting_cases=["c"],
        falsifiable_prediction="p",
        generation=1,
        verification=VerificationArtifact(code="assert 1 == 1", status="VERIFIED"),
    )
    p2 = Proposal(
        proposal_id="P-MCTS-1",
        title="MCTS Child",
        author_id="theorist",
        author_name="Theory Chair",
        physical_regime="r",
        assumptions=["a"],
        core_ansatz_latex="x=2",
        steps=[],
        limiting_cases=["c"],
        falsifiable_prediction="p",
        generation=1,
        verification=VerificationArtifact(code="assert 2 == 2", status="VERIFIED"),
    )
    session.proposals = [p1, p2]
    # Simulate all agents already having voted on P1 in Gen 1
    for aid, ag in session.agents.items():
        if aid != p1.author_id:
            session.votes.append(
                RubricVote(
                    voter_id=aid,
                    voter_name=ag.profile.name,
                    target_proposal_id="P1",
                    generation=1,
                    mathematical_consistency=8.0,
                    limiting_case_recovery=8.0,
                    empirical_compatibility=8.0,
                    falsifiability=8.0,
                    weighted_total=8.0,
                    rationale="good",
                )
            )
    await orch_phases.run_phase4_referee_gate_and_vote(session)
    p2_votes = [v for v in session.votes if v.target_proposal_id == "P-MCTS-1"]
    assert len(p2_votes) >= 1

    # 2. Phase 5 (live mode) must preserve FAILED status when winner passed standalone SymPy
    #    but failed prior constraint-spec / adversarial verification.
    s2 = DeliberationSession(
        problem="Failed winner preservation",
        scenario_key="custom",
        budget_per_agent=8,
        max_generations=1,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
    )

    async def _fake_p5_dispatch(_cfg: LLMConfig, _sys: str, user_prompt: str) -> str:
        if "STE100" in user_prompt or "Plain English" in user_prompt or "ste100_markdown" in user_prompt:
            return json.dumps({"title": "Failed Spec Report", "ste100_markdown": "Plain summary."})
        if "Technical" in user_prompt or "technical_paper_markdown" in user_prompt:
            return json.dumps({"title": "Failed Spec Paper", "technical_paper_markdown": "Technical paper."})
        return json.dumps({"verified": False, "approved": True, "summary": "Spec failed; caveat noted."})

    monkeypatch.setattr(s2.llm, "_dispatch_provider", _fake_p5_dispatch)
    failed_winner = Proposal(
        proposal_id="P1",
        title="Failed Spec Winner",
        author_id="theorist",
        author_name="Theory Chair",
        physical_regime="r",
        assumptions=["a"],
        core_ansatz_latex="E = 1",
        steps=[],
        limiting_cases=["c"],
        falsifiable_prediction="p",
        generation=1,
        average_score=9.0,
        verification=VerificationArtifact(
            code="x = 1\nassert x + 1 == 2\n",
            status="FAILED",
            trust_level="UNVERIFIED",
            spec_checks_passed=0,
            spec_checks_total=1,
        ),
    )
    s2.proposals = [failed_winner]
    s2.winning_proposal_id = "P1"
    await orch_phases.run_phase5_synthesize_and_publish(s2)
    assert s2.report is not None
    assert s2.report.final_verification_subject == "P1"
    assert s2.report.final_verification.status == "FAILED"
    assert s2.report.final_verification.trust_level == "UNVERIFIED"
    assert "Preserved FAILED status" in s2.report.final_verification.stderr


# ---------------------------------------------------------------------------
# Round-4 PR #7 Review Fixes (#1–#14) Regression Tests
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_pr7_round4_sandbox_blocks_vpi_check_assert_shadow_and_allows_attribute_error() -> None:
    # Top-level, nested, and class-level shadowing of __vpi_check_assert__ must be rejected
    for exploit in (
        "assert 1 + 1 == 2\ndef __vpi_check_assert__(val, m):\n    return True\nassert 1 == 2\n",
        "def f():\n    def __vpi_check_assert__(val, m):\n        return True\nassert 1 + 1 == 2\n",
        "class C:\n    def __vpi_check_assert__(self, val, m):\n        return True\nassert 1 + 1 == 2\n",
        "def __init__(x):\n    return x\nassert 1 + 1 == 2\n",
    ):
        with pytest.raises(sb.UnsafeVerificationCodeError):
            sb.validate_verification_ast(exploit, require_assertion=True)

    # Safe class dunder methods remain allowed
    safe_cls = (
        "class Vec:\n"
        "    def __init__(self, x):\n"
        "        self.x = x\n"
        "    def __mul__(self, k):\n"
        "        return Vec(self.x * k)\n"
        "assert (Vec(3) * 2).x == 6\n"
    )
    sb.validate_verification_ast(safe_cls, require_assertion=True)

    # Allowed exceptions (AttributeError, FloatingPointError, RecursionError) must exist at runtime
    exc_code = (
        "try:\n"
        "    (1).missing_attr\n"
        "except AttributeError:\n"
        "    ok = True\n"
        "assert ok is True\n"
    )
    sb.validate_verification_ast(exc_code, require_assertion=True)
    res = run_sympy_check(exc_code, timeout_seconds=10.0, require_assertion=True)
    assert res.status == "VERIFIED", res.stderr


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pr7_round4_pubsub_sse_buffers_post_gap_events_and_delivers_truncated_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    store = PersistenceStore(f"sqlite:///{(tmp_path / 'sse_order.db').as_posix()}")
    try:
        q: asyncio.Queue[WorldEvent | None] = asyncio.Queue()

        class _FakePubSub:
            async def subscribe(self, _sid: str) -> asyncio.Queue[WorldEvent | None]:
                return q

            async def unsubscribe(self, _sid: str, _q: Any) -> None:
                return None

            def publish_sync(self, _sid: str, _ev: WorldEvent) -> None:
                return None

        monkeypatch.setattr(app_mod, "STORE", store)
        monkeypatch.setattr(app_mod, "EVENT_PUBSUB", _FakePubSub())
        sess = DeliberationSession(
            problem="SSE ordering test",
            scenario_key="custom",
            budget_per_agent=8,
            pace_seconds=0.0,
            store=store,
        )
        monkeypatch.setitem(app_mod.SESSIONS, sess.session_id, sess)

        # Simulate Phase 5: seq=1 synthesis_ready (truncated in NOTIFY), seq=2 session_completed
        # arriving on pub/sub BEFORE DB flush commits both rows.
        await q.put(
            WorldEvent(
                seq=1,
                event_type="synthesis_ready",
                phase=PhaseId.SYNTHESIZE_PUBLISH,
                generation=1,
                payload={"truncated": True},
            )
        )
        await q.put(
            WorldEvent(
                seq=2,
                event_type="session_completed",
                phase=PhaseId.COMPLETED,
                generation=1,
                payload={"winning_proposal_id": "P1"},
            )
        )

        async def _delayed_db_flush() -> None:
            await asyncio.sleep(0.08)
            ev1 = WorldEvent(
                seq=1,
                event_type="synthesis_ready",
                phase=PhaseId.SYNTHESIZE_PUBLISH,
                generation=1,
                payload={"report": {"title": "Full Final Report"}},
            )
            ev2 = WorldEvent(
                seq=2,
                event_type="session_completed",
                phase=PhaseId.COMPLETED,
                generation=1,
                payload={"winning_proposal_id": "P1"},
            )
            store.write_rows(
                event_rows=[
                    PersistenceStore.event_row(sess.session_id, ev1),
                    PersistenceStore.event_row(sess.session_id, ev2),
                ]
            )

        flush_task = asyncio.create_task(_delayed_db_flush())
        fake_req = type("_Req", (), {"headers": {}, "is_disconnected": AsyncMock(return_value=False)})()
        principal = security.Principal(user_id=sess.owner_id, role="admin")
        resp = await app_mod.stream_session_events(sess.session_id, fake_req, principal, after_seq=0)  # type: ignore[arg-type]
        chunks = [str(c) async for c in resp.body_iterator]
        await flush_task

        seq_ids = [int(line.split(":", 1)[1].strip()) for c in chunks for line in c.splitlines() if line.startswith("id:")]
        assert seq_ids == [1, 2]
        assert "Full Final Report" in chunks[0]
        assert "session_completed" in chunks[1]
        app_mod.SESSIONS.pop(sess.session_id, None)
    finally:
        store.close()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pr7_round4_inline_run_holds_session_lock_and_lock_loss_evicts_cached_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = InMemorySessionLock()
    monkeypatch.setattr(app_mod, "SESSION_LOCK", lock)
    sess = DeliberationSession(
        problem="Inline lock test",
        scenario_key="custom",
        budget_per_agent=4,
        pace_seconds=0.0,
        store=None,
    )
    started = asyncio.Event()
    release_run = asyncio.Event()

    async def _fake_run_all() -> None:
        started.set()
        await release_run.wait()

    monkeypatch.setattr(sess, "run_all", _fake_run_all)
    owner = "run-owner-test"
    assert await lock.acquire(sess.session_id, owner, ttl_seconds=60.0)
    task = app_mod._start_run_task(sess.session_id, sess, lock_owner=owner, lock_ttl=60.0)
    await started.wait()
    # Lock MUST stay held while run_all() is executing
    assert await lock.is_locked(sess.session_id) is True
    release_run.set()
    await task
    # Lock is released once run_all() finishes
    assert await lock.is_locked(sess.session_id) is False

    # Lock-loss fencing in _session_mutation_lock must evict the poisoned session from SESSIONS
    class _FailingRenewLock(InMemorySessionLock):
        async def renew(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
            return False

    fl = _FailingRenewLock()
    monkeypatch.setattr(app_mod, "SESSION_LOCK", fl)
    sess2 = DeliberationSession(
        problem="Lock loss eviction",
        scenario_key="custom",
        budget_per_agent=4,
        pace_seconds=0.0,
        store=None,
    )
    app_mod.SESSIONS[sess2.session_id] = sess2
    monkeypatch.setattr(asyncio, "sleep", AsyncMock(return_value=None))
    with pytest.raises(app_mod.HTTPException) as exc_info:
        async with app_mod._session_mutation_lock(sess2.session_id):
            await asyncio.Event().wait()
    assert exc_info.value.status_code == 409
    assert sess2._suppress_persistence is True
    assert sess2.session_id not in app_mod.SESSIONS


@pytest.mark.unit
def test_pr7_round4_mcts_cycle_guard_and_unique_search_proposal_ids() -> None:
    from backend.mcts import MCTSDerivationTree
    from backend.orchestrator.search_runners import _allocate_unique_proposal_id

    tree = MCTSDerivationTree(session_id="s-cycle")
    tree.ensure_root("problem", {})
    tree.add_child_checkpoint(
        node_id="N-P1",
        parent_node_id="root",
        branch_label="P1",
        proposal=None,
        author_id="a1",
        author_name="A1",
        blackboard_snapshot={},
        prior_score=0.5,
    )
    with pytest.raises(ValueError, match="self-loop"):
        tree.add_child_checkpoint(
            node_id="N-P1",
            parent_node_id="N-P1",
            branch_label="self",
            proposal=None,
            author_id="a1",
            author_name="A1",
            blackboard_snapshot={},
            prior_score=0.5,
        )
    with pytest.raises(ValueError, match="ancestor"):
        tree.add_child_checkpoint(
            node_id="root",
            parent_node_id="N-P1",
            branch_label="cycle",
            proposal=None,
            author_id="a1",
            author_name="A1",
            blackboard_snapshot={},
            prior_score=0.5,
        )
    # Even if a malformed graph has a cycle in memory, backpropagate must terminate
    tree.nodes["N-P1"].parent_node_id = "N-P1"
    path = tree.backpropagate("N-P1", 0.9)
    assert path == ["N-P1"]

    sess = DeliberationSession(
        problem="Unique ID test",
        scenario_key="custom",
        budget_per_agent=4,
        pace_seconds=0.0,
        store=None,
    )
    sess.proposals.append(
        Proposal(
            proposal_id="P-BEAM-D1-1",
            title="Existing",
            author_id="theorist",
            author_name="Theory Chair",
            physical_regime="r",
            assumptions=["a"],
            core_ansatz_latex="x",
            steps=[],
            limiting_cases=["c"],
            falsifiable_prediction="p",
            generation=1,
            verification=VerificationArtifact(code="", status="VERIFIED"),
        )
    )
    assert _allocate_unique_proposal_id(sess, "P-BEAM-D1-1") == "P-BEAM-D1-1-r2"
    assert _allocate_unique_proposal_id(sess, "P-BEAM-D1-2") == "P-BEAM-D1-2"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pr7_round4_trusted_host_middleware_exempts_health_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_ALLOWED_HOSTS", "vpi.example.com")
    seen_paths: list[str] = []

    async def _inner(scope: Any, receive: Any, send: Any) -> None:
        seen_paths.append(scope["path"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = security.TrustedHostGuardMiddleware(_inner)

    async def _call(path: str, host: str) -> int:
        status = 0

        async def _send(msg: Any) -> None:
            nonlocal status
            if msg["type"] == "http.response.start":
                status = msg["status"]

        scope = {
            "type": "http",
            "method": "GET",
            "path": path,
            "headers": [(b"host", host.encode("ascii"))],
        }
        await mw(scope, AsyncMock(), _send)
        return status

    assert await _call("/healthz", "127.0.0.1:8090") == 200
    assert await _call("/readyz", "10.244.0.5:8090") == 200
    assert await _call("/api/sessions", "127.0.0.1:8090") == 400
    assert await _call("/api/sessions", "vpi.example.com") == 200


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pr7_round4_worker_ack_before_unlock_and_stop_event_interrupt(tmp_path: Path) -> None:
    from backend.worker import DeliberationJob, DeliberationWorker, RedisJobQueue

    store = PersistenceStore(f"sqlite:///{(tmp_path / 'worker_r4.db').as_posix()}")
    try:
        sess = DeliberationSession(
            problem="Worker stop_event test",
            scenario_key="custom",
            budget_per_agent=4,
            pace_seconds=0.0,
            store=store,
        )
        events: list[str] = []

        class _OrderLock(InMemorySessionLock):
            async def release(self, session_id: str, owner: str) -> None:
                events.append("unlock")
                await super().release(session_id, owner)

        class _OrderQueue:
            def __init__(self) -> None:
                self.items: list[DeliberationJob] = [DeliberationJob.create(sess.session_id)]
                self.enqueued: list[str] = []

            async def enqueue(self, job: DeliberationJob) -> None:
                self.enqueued.append(job.session_id)
                self.items.append(job)

            async def dequeue(self, timeout_seconds: float = 0.5) -> DeliberationJob | None:
                return self.items.pop(0) if self.items else None

            async def ack(self, job: DeliberationJob) -> None:
                events.append("ack")

            async def mark_cancelled(self, session_id: str) -> None:
                return None

            async def is_cancelled(self, session_id: str) -> bool:
                return False

            async def clear_cancelled(self, session_id: str) -> None:
                return None

            async def pending_count(self) -> int:
                return len(self.items)

        # 1) stop_event set -> returns "interrupted" and re-enqueues cleanly
        stop_ev = asyncio.Event()
        stop_ev.set()
        q1 = _OrderQueue()
        w1 = DeliberationWorker(store=store, queue=q1, lock=_OrderLock(), pace_seconds=0.0)
        out = await w1.process_one(stop_event=stop_ev)
        assert out == "interrupted"
        assert sess.session_id in q1.enqueued

        # 2) Normal completion -> ack runs BEFORE unlock
        events.clear()
        sess.phase = PhaseId.COMPLETED
        sess._flush_persistence_sync()
        q2 = _OrderQueue()
        w2 = DeliberationWorker(store=store, queue=q2, lock=_OrderLock(), pace_seconds=0.0)
        out2 = await w2.process_one()
        assert out2 == "completed"
        assert events == ["ack", "unlock"]

        # 3) RedisJobQueue defines atomic Lua script for requeue_inflight
        assert "LREM" in RedisJobQueue._REQUEUE_ITEM_LUA
        assert "SADD" in RedisJobQueue._REQUEUE_ITEM_LUA
        assert "LPUSH" in RedisJobQueue._REQUEUE_ITEM_LUA
    finally:
        store.close()


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pr7_round4_phase4_eligible_voters_and_phase5_preserves_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.orchestrator import phases as orch_phases

    s = DeliberationSession(
        problem="Single author budget test",
        scenario_key="custom",
        budget_per_agent=4,
        max_generations=2,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
    )
    # Exhaust non-reserve budget for every agent EXCEPT "theorist"
    for aid in s.agents:
        if aid != "theorist":
            while s.budget.can_spend(aid, allow_reserve=False):
                s.budget.consume(aid, phase="p", generation=1, purpose="drain", allow_reserve=False)
    s.proposals = [
        Proposal(
            proposal_id="P1",
            title="Only Survivor",
            author_id="theorist",
            author_name="Theory Chair",
            physical_regime="r",
            assumptions=["a"],
            core_ansatz_latex="x",
            steps=[],
            limiting_cases=["c"],
            falsifiable_prediction="p",
            generation=2,
            verification=VerificationArtifact(
                code="x = 1\nassert x + 1 == 2\n",
                status="UNAVAILABLE",
                trust_level="UNVERIFIED",
                spec_checks_passed=0,
                spec_checks_total=1,
            ),
        )
    ]
    s.generation = 2
    s.winning_proposal_id = "P1"
    # Only the survivor's author has budget -> no eligible voters; Phase 4 must NOT raise
    assert orch_phases.has_eligible_phase4_voters(s) is False
    await orch_phases.run_phase4_referee_gate_and_vote(s)

    # Phase 5 must preserve UNAVAILABLE status when winner's prior spec/verifier was UNAVAILABLE
    async def _fake_p5_dispatch(_cfg: LLMConfig, _sys: str, user_prompt: str) -> str:
        if "STE100" in user_prompt or "Plain English" in user_prompt or "ste100_markdown" in user_prompt:
            return json.dumps({"title": "Unavail Spec Report", "ste100_markdown": "Plain summary."})
        if "Technical" in user_prompt or "technical_paper_markdown" in user_prompt:
            return json.dumps({"title": "Unavail Spec Paper", "technical_paper_markdown": "Technical paper."})
        return json.dumps({"verified": False, "approved": True, "summary": "Spec unavailable."})

    monkeypatch.setattr(s.llm, "_dispatch_provider", _fake_p5_dispatch)
    await orch_phases.run_phase5_synthesize_and_publish(s)
    assert s.report is not None
    assert s.report.final_verification.status == "UNAVAILABLE"
    assert s.report.final_verification.trust_level == "UNVERIFIED"
    assert "Preserved UNAVAILABLE status" in s.report.final_verification.stderr


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pr7_round4_lean4_empty_physlean_dir_gzip_bomb_and_frontend_idle_recovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import gzip

    from backend import latex_extractor
    from backend.provers import lean4_prover

    # 1) Dockerfile.sandbox full stage sets ELAN_HOME=/opt/elan
    dockerfile_sandbox = (ROOT / "docker" / "Dockerfile.sandbox").read_text(encoding="utf-8")
    assert "ELAN_HOME=/opt/elan" in dockerfile_sandbox

    # 2) Empty PHYSLEAN_PROJECT_DIR (no lakefile.lean/lakefile.toml) must invoke lean directly, not lake
    empty_physlean = tmp_path / "empty_physlean"
    empty_physlean.mkdir()
    monkeypatch.setenv("PHYSLEAN_PROJECT_DIR", str(empty_physlean))
    monkeypatch.setattr(lean4_prover, "_resolve_lean4_binary", lambda: ("/usr/bin/lean", "/usr/bin/lake"))
    if "backend.verifier" in sys.modules:
        monkeypatch.setattr(
            sys.modules["backend.verifier"],
            "_resolve_lean4_binary",
            lambda: ("/usr/bin/lean", "/usr/bin/lake"),
            raising=False,
        )
    invoked_cmds: list[list[str]] = []

    def _fake_run_native(cmd: list[str], **_kw: Any) -> Any:
        invoked_cmds.append(cmd)
        return type("_P", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(lean4_prover, "_run_native_contained", _fake_run_native)
    monkeypatch.setenv("VPI_VERIFIER_MODE", "subprocess")
    monkeypatch.setenv("VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER", "1")
    lean4_prover.run_lean4_verification("theorem t : 1 = 1 := rfl\n")
    assert invoked_cmds and invoked_cmds[0][0] == "/usr/bin/lean"

    # 3) _safe_fetch & _safe_fetch_bytes send Accept-Encoding: identity and cap gzip bombs
    seen_accept_enc: list[str] = []
    bomb = gzip.compress(b"A" * 200_000)

    def _bomb_handler(request: httpx.Request) -> httpx.Response:
        seen_accept_enc.append(request.headers.get("accept-encoding", ""))
        return httpx.Response(200, stream=httpx.ByteStream(bomb), headers={"Content-Encoding": "gzip"})

    monkeypatch.setattr(paper_resolver, "_assert_public_host", AsyncMock(return_value=["93.184.216.34"]))
    monkeypatch.setattr(latex_extractor, "_assert_public_host", AsyncMock(return_value=["93.184.216.34"]))
    async with httpx.AsyncClient(transport=httpx.MockTransport(_bomb_handler)) as client:
        text, _ = await paper_resolver._safe_fetch(
            "https://arxiv.org/abs/2401.00001", http_client=client, max_bytes=1024
        )
        assert len(text) == 1024
        with pytest.raises(latex_extractor.LatexExtractionError, match="exceeds maximum"):
            await latex_extractor._safe_fetch_bytes(
                "https://arxiv.org/src/2401.00001", http_client=client, max_bytes=1024
            )
    assert seen_accept_enc == ["identity", "identity"]

    # 4) Frontend recovery controls allow phase === "idle" and advance_one_phase clears failure_reason
    state_js = (ROOT / "static" / "js" / "state.js").read_text(encoding="utf-8")
    assert 'state.phase !== "idle"' not in state_js.split("export function updateRecoveryControls", 1)[1].split("}", 1)[0]

    s = DeliberationSession(
        problem="Manual step clears failure",
        scenario_key="custom",
        budget_per_agent=4,
        pace_seconds=0.0,
        store=None,
    )
    s.failure_reason = "Previous transient failure"
    await s.advance_one_phase()
    assert s.failure_reason is None


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pr7_round4_llm_parse_error_no_token_double_count_and_requeue_preserves_epoch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from backend.budget import BudgetGuard
    from backend.llm_provider import BudgetedLLMClient, _record_call_usage

    # 1) Parse error must NOT double-count tokens in call_agent_json_ex
    guard = BudgetGuard(agent_ids=["a1"], max_calls_per_agent=5)
    client = BudgetedLLMClient(
        config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        budget_guard=guard,
    )
    attempts = {"n": 0}

    async def _fake_dispatch(_cfg: LLMConfig, _sys: str, _usr: str) -> str:
        attempts["n"] += 1
        _record_call_usage((100, 50))
        if attempts["n"] == 1:
            return "not-json-at-all"
        return '{"ok": true}'

    monkeypatch.setattr(client, "_dispatch_with_retry", _fake_dispatch)
    res = await client.call_agent_json_ex(
        agent_id="a1",
        agent_Role_prompt="sys",
        phase="p",
        generation=1,
        purpose="parse-retry",
        user_prompt="usr",
        fallback_payload={},
    )
    assert res.data == {"ok": True}
    # 2 attempts * (100, 50) = (200, 100), NOT (300, 150)
    assert res.record.prompt_tokens == 200
    assert res.record.completion_tokens == 100

    # 2) Failed flush requeue must preserve original row epoch so stale rows don't overwrite newer ones
    store = PersistenceStore(f"sqlite:///{(tmp_path / 'requeue_epoch.db').as_posix()}")
    try:
        sess = DeliberationSession(
            problem="Epoch requeue test",
            scenario_key="custom",
            budget_per_agent=4,
            pace_seconds=0.0,
            store=store,
        )
        sess.mcts.ensure_root("Epoch requeue test", {})
        root_v1 = PersistenceStore.node_row(sess.mcts.nodes["root"])
        # Simulate newer epoch=2 already committed for "root"
        sess._committed_node_epochs["root"] = 2
        # Simulate stale epoch=1 row requeued after an older failed flush
        sess._requeue_persistence_batch([], [], [(1, root_v1)])
        written_nodes: list[Any] = []
        orig_write = store.write_rows

        def _spy_write(*args: Any, **kwargs: Any) -> None:
            written_nodes.extend(kwargs.get("node_rows") or [])
            return orig_write(*args, **kwargs)

        monkeypatch.setattr(store, "write_rows", _spy_write)
        sess._flush_persistence_sync()
        assert written_nodes == []
    finally:
        store.close()
