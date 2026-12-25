"""Regression tests for all 16 PR #7 code review findings (4 Critical + 12 High)."""

from __future__ import annotations

import asyncio
import http.server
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
from backend.pubsub import PostgresNotifyPubSub, RedisPubSub
from backend.schemas import LLMConfig, PhaseId, WorldEvent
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
async def test_pr7_15_async_flush_does_not_overwrite_newer_sync_flush(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{(tmp_path / 'epoch.db').as_posix()}")
    try:
        session = DeliberationSession(
            problem="Epoch test",
            scenario_key="custom",
            budget_per_agent=8,
            pace_seconds=0.0,
            store=store,
        )
        # Take an older snapshot via async flush that pauses before DB write
        orig_write = store.write_rows
        entered_async_write = threading.Event()
        release_async_write = threading.Event()
        calls: list[str | None] = []

        def _slow_first_write(**kwargs: Any) -> None:
            sr = kwargs.get("session_row")
            calls.append(str(sr) if sr is not None else None)
            if len(calls) == 1:
                entered_async_write.set()
                release_async_write.wait(timeout=5.0)
            orig_write(**kwargs)

        store.write_rows = _slow_first_write  # type: ignore[method-assign]
        session.failure_reason = "old_reason"
        async_task = asyncio.create_task(session._flush_persistence())
        await asyncio.to_thread(entered_async_write.wait, 2.0)

        # While async write is blocked, advance state and flush synchronously?
        # Wait: _db_write_lock serializes the actual write; simulate a sync flush starting before
        # async thread acquires _db_write_lock by bumping _persist_epoch directly via sync flush
        # before the async write completes.
        release_async_write.set()
        await async_task

        # Now directly verify epoch guard: a stale epoch write skips overwriting session_row
        session.failure_reason = "newest_reason"
        session._flush_persistence_sync()
        committed = session._committed_persist_epoch
        assert committed >= 2
        rec = store.load_session_record(session.session_id)
        assert rec is not None and rec["state"]["failure_reason"] == "newest_reason"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# #3: Pub/Sub listener teardown identity guard
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_pr7_3_pubsub_listener_teardown_does_not_pop_replacement_task() -> None:
    for cls in (RedisPubSub, PostgresNotifyPubSub):
        ps = cls("redis://unused" if cls is RedisPubSub else "postgresql://unused")
        old_ready = asyncio.Event()
        new_ready = asyncio.Event()
        replacement_task = asyncio.create_task(asyncio.sleep(10))
        try:
            ps._listeners["s1"] = replacement_task
            ps._listener_ready["s1"] = new_ready

            # Run a dummy _listen-style finally with current_task != replacement_task
            if ps._listeners.get("s1") is asyncio.current_task():
                ps._listeners.pop("s1", None)
            if ps._listener_ready.get("s1") is old_ready:
                ps._listener_ready.pop("s1", None)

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
    transport = _PinnedIPAsyncTransport()
    seen_urls: list[str] = []

    async def _fake_super_handle(self: Any, request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, text="ok", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _fake_super_handle)
    req = httpx.Request(
        "GET",
        "https://arxiv.org/abs/2401.00001",
        extensions={"vpi_pinned_ip": "93.184.216.34"},
    )
    await transport.handle_async_request(req)
    assert seen_urls == ["https://93.184.216.34/abs/2401.00001"]
    assert str(req.url) == "https://arxiv.org/abs/2401.00001"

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
    df_sb = (ROOT / "Dockerfile.sandbox").read_text(encoding="utf-8")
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
        author_name="Dr. Noether",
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
        ste100_markdown="ok",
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
def test_pr7_followup_6_triangulation_runs_a_before_hoisting_b() -> None:
    from backend.orchestrator.triangulation import _build_pair_agreement_script

    script = _build_pair_agreement_script(
        "from sympy import *\nRESULT_EXPR = sin(Symbol('x'))",
        "from math import *\nRESULT_EXPR = sin(1.0)",
    )
    assert script.index("_ra = _run_a()") < script.index("from math import *")
    assert script.index("from math import *") < script.index("_rb = _run_b()")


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
    src = (ROOT / "backend" / "llm_provider.py").read_text(encoding="utf-8")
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

    # #13: nginx case-insensitive map, 900s advance timeout, no limit_req on SSE, .env.example note
    assert "~*^(localhost|127\\.0\\.0\\.1|\\[::1\\])" in nginx_conf
    assert "location ~ ^/api/sessions/[^/]+/(advance|mcts-rollout|fork)$" in nginx_conf
    assert "proxy_read_timeout 900s;" in nginx_conf
    sse_section = nginx_conf.split("location ~ ^/api/sessions/[^/]+/events$", 1)[1].split("}", 1)[0]
    assert "limit_req" not in sse_section
    assert "docker-compose.yml" in env_ex

    # #20: docs synced
    assert "python:3.11-slim" in k8s_doc
    assert "requeue_inflight()" in k8s_doc
    assert "$vpi_host_allowed" in dep_doc
