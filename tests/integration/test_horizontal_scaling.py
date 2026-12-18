"""Integration tests for Group 9 horizontal scaling: external worker, lock exclusion, pub/sub SSE, and shared rate limits."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from backend import app as app_mod
from backend.persistence import PersistenceStore
from backend.pubsub import InMemoryPubSub
from backend.schemas import PhaseId
from backend.security import RedisRateLimitBackend, SlidingWindowRateLimiter
from backend.worker import (
    DeliberationWorker,
    InMemoryJobQueue,
    InMemorySessionLock,
)


class _FakeRedisScriptClient:
    """In-memory stub simulating `redis.Redis.register_script` for sliding-window tests."""

    def __init__(self) -> None:
        self._zsets: dict[str, list[tuple[str, float]]] = {}

    def register_script(self, _lua: str) -> Callable[..., int]:
        def _run(*, keys: list[str], args: list[Any]) -> int:
            key = keys[0]
            now = float(args[0])
            window = float(args[1])
            max_events = int(args[2])
            member = str(args[3])
            bucket = [m for m in self._zsets.get(key, []) if m[1] > now - window]
            if len(bucket) >= max_events:
                self._zsets[key] = bucket
                return 0
            bucket.append((member, now))
            self._zsets[key] = bucket
            return 1

        return _run


@pytest.mark.integration
@pytest.mark.asyncio
async def test_external_worker_enqueue_execution_and_duplicate_lock_exclusion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_WORKER_MODE", "external")
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)

    orig_store = app_mod.STORE
    orig_queue = app_mod.JOB_QUEUE
    orig_lock = app_mod.SESSION_LOCK
    orig_pubsub = app_mod.EVENT_PUBSUB

    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'scale_worker.db'}")
    queue = InMemoryJobQueue()
    lock = InMemorySessionLock()
    pubsub = InMemoryPubSub()
    app_mod.set_persistence_store(store)
    app_mod.set_scale_backends(queue=queue, lock=lock, pubsub=pubsub)

    try:
        transport = httpx.ASGITransport(app=app_mod.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            resp = await client.post(
                "/api/sessions",
                json={
                    "problem": "QCD k-string scaling",
                    "scenario_key": "qcd_k_string",
                    "budget_per_agent": 12,
                    "max_generations": 1,
                    "search_mode": "standard",
                    "auto_run": True,
                },
            )
            assert resp.status_code == 200
            sid = resp.json()["session_id"]

            # External mode must enqueue instead of spawning an in-process task.
            assert sid not in app_mod.SESSION_TASKS
            assert await queue.pending_count() == 1

            # While a worker holds the distributed lock, manual /advance returns 409.
            assert await lock.acquire(sid, "probe-holder", ttl_seconds=30.0) is True
            try:
                adv = await client.post(f"/api/sessions/{sid}/advance")
                assert adv.status_code == 409
            finally:
                await lock.release(sid, "probe-holder")

        worker_a = DeliberationWorker(
            store=store, queue=queue, lock=lock, pubsub=pubsub, pace_seconds=0.0
        )
        worker_b = DeliberationWorker(
            store=store, queue=queue, lock=lock, pubsub=pubsub, pace_seconds=0.0
        )

        # Two workers racing for the same session_id: exactly one runs, the other gets "locked".
        res_a, res_b = await asyncio.gather(
            worker_a.execute_session_job(sid),
            worker_b.execute_session_job(sid),
        )
        assert sorted([res_a, res_b]) == ["completed", "locked"]

        rec = store.load_session_record(sid)
        assert rec is not None
        assert rec["phase"] == PhaseId.COMPLETED.value
        assert await lock.is_locked(sid) is False
    finally:
        app_mod.set_scale_backends(queue=orig_queue, lock=orig_lock, pubsub=orig_pubsub)
        app_mod.set_persistence_store(orig_store)
        await pubsub.close()
        store.close()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_cross_process_pubsub_sse_fanout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_WORKER_MODE", "external")
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)

    orig_store = app_mod.STORE
    orig_queue = app_mod.JOB_QUEUE
    orig_lock = app_mod.SESSION_LOCK
    orig_pubsub = app_mod.EVENT_PUBSUB

    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'scale_pubsub.db'}")
    queue = InMemoryJobQueue()
    lock = InMemorySessionLock()
    pubsub = InMemoryPubSub()
    app_mod.set_persistence_store(store)
    app_mod.set_scale_backends(queue=queue, lock=lock, pubsub=pubsub)

    try:
        transport = httpx.ASGITransport(app=app_mod.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            created = await client.post(
                "/api/sessions",
                json={
                    "problem": "QCD k-string pubsub fanout",
                    "scenario_key": "qcd_k_string",
                    "budget_per_agent": 12,
                    "max_generations": 1,
                    "search_mode": "standard",
                    "auto_run": False,
                },
            )
            assert created.status_code == 200
            sid = created.json()["session_id"]

            # Evict API in-memory session so SSE relies solely on pub/sub from the worker replica.
            app_mod.SESSIONS.clear()

            worker = DeliberationWorker(
                store=store, queue=queue, lock=lock, pubsub=pubsub, pace_seconds=0.01
            )

            received: list[tuple[int, str]] = []

            async def _consume_sse() -> None:
                async with client.stream("GET", f"/api/sessions/{sid}/events") as sse:
                    assert sse.status_code == 200
                    current_id: int | None = None
                    async for line in sse.aiter_lines():
                        if line.startswith("id: "):
                            current_id = int(line[4:].strip())
                        elif line.startswith("data: "):
                            ev = json.loads(line[6:])
                            received.append((current_id or ev["seq"], ev["event_type"]))
                            if ev["event_type"] == "session_completed":
                                break

            sse_task = asyncio.create_task(_consume_sse())
            await asyncio.sleep(0.05)
            outcome = await worker.execute_session_job(sid)
            assert outcome == "completed"
            await asyncio.wait_for(sse_task, timeout=15.0)

            event_types = [etype for _, etype in received]
            seqs = [seq for seq, _ in received]
            assert "phase_changed" in event_types
            assert "proposal_posted" in event_types
            assert "session_completed" in event_types
            assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    finally:
        app_mod.set_scale_backends(queue=orig_queue, lock=orig_lock, pubsub=orig_pubsub)
        app_mod.set_persistence_store(orig_store)
        await pubsub.close()
        store.close()


@pytest.mark.integration
def test_shared_distributed_rate_limiter_enforces_global_quota_across_replicas(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake_redis = _FakeRedisScriptClient()
    backend = RedisRateLimitBackend(client=fake_redis)

    replica_a = SlidingWindowRateLimiter(
        max_events=3, window_seconds=60.0, namespace="session_create", backend=backend
    )
    replica_b = SlidingWindowRateLimiter(
        max_events=3, window_seconds=60.0, namespace="session_create", backend=backend
    )

    # 3 total requests split across two independent replicas succeed; 4th hits 429 globally.
    replica_a.check("203.0.113.10")
    replica_b.check("203.0.113.10")
    replica_a.check("203.0.113.10")
    with pytest.raises(HTTPException) as exc_info:
        replica_b.check("203.0.113.10")
    assert exc_info.value.status_code == 429

    # Different client IP still has its own quota.
    replica_b.check("203.0.113.11")

    # Transient backend failure falls back cleanly to local sliding-window enforcement.
    class _BrokenBackend:
        def check_and_record(
            self,
            namespace: str,
            key: str,
            now: float,
            window_seconds: float,
            max_events: int,
        ) -> bool:
            raise ConnectionError("redis unreachable")

    degraded = SlidingWindowRateLimiter(
        max_events=1, window_seconds=60.0, namespace="session_create", backend=_BrokenBackend()
    )
    with caplog.at_level(logging.WARNING):
        degraded.check("203.0.113.20")
        with pytest.raises(HTTPException) as fallback_exc:
            degraded.check("203.0.113.20")
    assert fallback_exc.value.status_code == 429
    assert "Distributed rate-limit backend failed" in caplog.text
