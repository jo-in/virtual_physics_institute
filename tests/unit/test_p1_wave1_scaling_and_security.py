"""Unit regression tests for P1 Wave 1: scaling, worker, pub/sub, security & logging."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from backend import logging_config, pubsub, security, worker
from backend.schemas import PhaseId, WorldEvent


@pytest.mark.unit
def test_p1_27_is_trusted_proxy_peer_fails_closed_on_invalid_trusted_proxies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_TRUST_PROXY_HEADERS", "1")
    monkeypatch.setenv("VPI_TRUSTED_PROXIES", "not-a-valid-cidr")
    assert security.is_trusted_proxy_peer("172.28.0.10") is False


@pytest.mark.unit
def test_p1_27_configured_allowed_hosts_strips_ports_and_ipv6_brackets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_ALLOWED_HOSTS", "example.com:8443, [::1]:8090, *.vpi.local")
    allowed = security.configured_allowed_hosts()
    assert "example.com" in allowed
    assert "::1" in allowed
    assert "*.vpi.local" in allowed


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_27_trusted_host_guard_rejects_duplicate_host_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_ALLOWED_HOSTS", "example.com")
    called = False

    async def _inner(scope: Any, receive: Any, send: Any) -> None:
        nonlocal called
        called = True

    mw = security.TrustedHostGuardMiddleware(_inner)
    sent: list[dict[str, Any]] = []

    async def _send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    async def _recv() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {
        "type": "http",
        "headers": [(b"host", b"example.com"), (b"host", b"evil.com")],
    }
    await mw(scope, _recv, _send)
    assert called is False
    assert sent[0]["status"] == 400


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_27_body_size_limit_middleware_rejects_oversized_content_length_and_stream() -> None:
    async def _inner(scope: Any, receive: Any, send: Any) -> None:
        while True:
            msg = await receive()
            if not msg.get("more_body", False):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = security.BodySizeLimitMiddleware(_inner, max_bytes=32)

    # 1. Content-Length over limit
    sent1: list[dict[str, Any]] = []

    async def _send1(msg: dict[str, Any]) -> None:
        sent1.append(msg)

    async def _recv1() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    await mw({"type": "http", "headers": [(b"content-length", b"100")]}, _recv1, _send1)
    assert sent1[0]["status"] == 413

    # 2. Streamed body over limit without Content-Length
    sent2: list[dict[str, Any]] = []
    chunks = [b"A" * 20, b"B" * 20]

    async def _send2(msg: dict[str, Any]) -> None:
        sent2.append(msg)

    async def _recv2() -> dict[str, Any]:
        chunk = chunks.pop(0) if chunks else b""
        return {"type": "http.request", "body": chunk, "more_body": bool(chunks)}

    await mw({"type": "http", "headers": []}, _recv2, _send2)
    assert sent2[0]["status"] == 413


@pytest.mark.unit
def test_p1_27_logging_redacts_args_single_quoted_dicts_headers_and_cookies() -> None:
    text = (
        "{'client_secret': 'topsecret123', 'access_token': 'tok_abc'} "
        "x-api-key: my-key-123 vpi_session=sess_xyz; vpi_oidc_bind=bind_999"
    )
    redacted = logging_config.redact_text(text)
    assert "topsecret123" not in redacted
    assert "tok_abc" not in redacted
    assert "my-key-123" not in redacted
    assert "sess_xyz" not in redacted
    assert "bind_999" not in redacted

    filt = logging_config._RedactingFilter()
    rec = logging.LogRecord(
        name="backend.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Failed login with %s",
        args=("Bearer secret_bearer_val",),
        exc_info=None,
    )
    assert filt.filter(rec) is True
    assert "secret_bearer_val" not in str(rec.args)


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_23_local_fanout_pushes_close_sentinel_on_overflow() -> None:
    fanout = pubsub._LocalFanout()
    q = fanout.add("abcdef1234", maxsize=1)
    ev1 = WorldEvent(seq=1, event_type="ping", phase=PhaseId.IDLE, generation=0, payload={})
    ev2 = WorldEvent(seq=2, event_type="ping", phase=PhaseId.IDLE, generation=0, payload={})
    fanout.deliver("abcdef1234", ev1)
    fanout.deliver("abcdef1234", ev2)  # triggers QueueFull eviction
    assert await q.get() is None
    assert fanout.has("abcdef1234") is False


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_5_inmemory_job_queue_deduplicates_session_id() -> None:
    q = worker.InMemoryJobQueue()
    j1 = worker.DeliberationJob.create("abcdef1234")
    j2 = worker.DeliberationJob.create("abcdef1234")
    await q.enqueue(j1)
    await q.enqueue(j2)
    assert await q.pending_count() == 1
    out = await q.dequeue(timeout_seconds=0.1)
    assert out is not None and out.session_id == "abcdef1234"
    assert await q.pending_count() == 0


@pytest.mark.asyncio
@pytest.mark.unit
async def test_p1_7_redis_job_queue_discards_poison_json_and_acks_exact_raw() -> None:
    class _FakeRedis:
        def __init__(self) -> None:
            self.items: list[str] = ["{not-valid-json", worker.DeliberationJob.create("abcdef1234").to_json()]
            self.removed: list[tuple[str, Any]] = []
            self.srem_calls: list[str] = []

        async def blmove(self, *_a: Any, **_kw: Any) -> str | None:
            return self.items.pop(0) if self.items else None

        async def lrem(self, key: str, _count: int, val: Any) -> int:
            self.removed.append((key, val))
            return 1

        async def srem(self, _key: str, sid: str) -> int:
            self.srem_calls.append(sid)
            return 1

    fake = _FakeRedis()
    q = worker.RedisJobQueue(redis_url="redis://unused", client=fake)
    assert await q.dequeue(timeout_seconds=1.0) is None
    assert fake.removed == [(worker.RedisJobQueue.PROCESSING_KEY, "{not-valid-json")]

    job = await q.dequeue(timeout_seconds=1.0)
    assert job is not None
    await q.ack(job)
    assert len(fake.removed) == 2
    assert "abcdef1234" in fake.srem_calls


@pytest.mark.static
def test_p1_25_postgres_advisory_lock_casts_oid_parameters() -> None:
    from pathlib import Path

    src = (
        Path(__file__).resolve().parents[2]
        / "packages"
        / "agentic-science-core"
        / "src"
        / "agentic_science_core"
        / "worker.py"
    ).read_text(encoding="utf-8")
    assert "classid = %s::oid AND objid = %s::oid" in src
    assert "granted = true" in src
    assert "current_database()" in src
    assert "bigint::oid" not in src
