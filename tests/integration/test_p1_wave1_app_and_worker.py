"""Integration regression tests for P1 Wave 1: app lifecycle, snapshot redaction, SSE & worker lock loss."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from backend import app as app_mod
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.pubsub import InMemoryPubSub
from backend.schemas import PhaseId
from backend.worker import DeliberationWorker, InMemoryJobQueue, InMemorySessionLock


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p1_22_partial_report_rejects_completed_session_and_redacts_non_admin_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_API_TOKENS", "alice:alice-tok:user,boss:boss-tok:admin")
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)

    orig_store = app_mod.STORE
    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'p1_wave1.db'}")
    app_mod.set_persistence_store(store)
    try:
        transport = httpx.ASGITransport(app=app_mod.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            headers = {"Authorization": "Bearer alice-tok"}
            resp = await client.post(
                "/api/sessions",
                headers=headers,
                json={
                    "problem": "QCD k-string scaling",
                    "scenario_key": "qcd_k_string",
                    "budget_per_agent": 12,
                    "max_generations": 1,
                    "search_mode": "standard",
                    "auto_run": False,
                },
            )
            assert resp.status_code == 200
            snap = resp.json()
            sid = snap["session_id"]
            # P1-24: non-admin snapshot must not disclose local SQLite filesystem path
            assert "location" not in snap["storage"]

            # Mark session completed with a non-incomplete report directly to verify P1-22 guard
            sess = app_mod.SESSIONS[sid]
            sess.phase = PhaseId.COMPLETED
            pr = await client.post(f"/api/sessions/{sid}/partial-report", headers=headers)
            assert pr.status_code == 409
            assert "completed" in pr.json()["detail"].lower()
    finally:
        app_mod.set_persistence_store(orig_store)
        store.close()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p1_2_worker_aborts_execution_when_lock_renewal_returns_false(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'lock_loss.db'}")
    store.init_db()

    class _LosingLock(InMemorySessionLock):
        async def renew(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
            return False

    lock = _LosingLock()
    queue = InMemoryJobQueue()
    worker = DeliberationWorker(
        store=store,
        queue=queue,
        lock=lock,
        lock_ttl_seconds=0.15,
        pace_seconds=0.0,
    )

    class _HangingSession:
        def __init__(self) -> None:
            self.phase = PhaseId.IDLE
            self.failure_reason: str | None = None

        async def advance_one_phase(self) -> None:
            await asyncio.sleep(5.0)

        def mark_cancelled(self, reason: str, flush: bool = True) -> None:
            return None

        def mark_failed(self, reason: str) -> None:
            return None

        async def _flush_persistence(self) -> None:
            return None

    monkeypatch.setattr(
        DeliberationSession,
        "restore_from_store",
        classmethod(lambda cls, **kwargs: _HangingSession()),
    )

    try:
        outcome = await asyncio.wait_for(worker.execute_session_job("abcdef1234"), timeout=2.0)
        assert outcome == "locked"
    finally:
        store.close()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p1_25_worker_cancels_in_flight_phase_mid_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'mid_cancel.db'}")
    store.init_db()
    lock = InMemorySessionLock()
    queue = InMemoryJobQueue()
    worker = DeliberationWorker(
        store=store,
        queue=queue,
        lock=lock,
        lock_ttl_seconds=0.3,
        pace_seconds=0.0,
    )

    class _SlowCancelSession:
        def __init__(self) -> None:
            self.phase = PhaseId.IDLE
            self.failure_reason: str | None = None
            self.cancelled = False

        async def advance_one_phase(self) -> None:
            await asyncio.sleep(5.0)

        def mark_cancelled(self, reason: str, flush: bool = True) -> None:
            self.cancelled = True

        def mark_failed(self, reason: str) -> None:
            return None

        async def _flush_persistence(self) -> None:
            return None

    fake = _SlowCancelSession()
    monkeypatch.setattr(
        DeliberationSession,
        "restore_from_store",
        classmethod(lambda cls, **kwargs: fake),
    )

    async def _cancel_soon() -> None:
        await asyncio.sleep(0.1)
        await queue.mark_cancelled("abcdef5678")

    try:
        cancel_task = asyncio.create_task(_cancel_soon())
        outcome = await asyncio.wait_for(worker.execute_session_job("abcdef5678"), timeout=2.0)
        await cancel_task
        assert outcome == "cancelled"
        assert fake.cancelled is True
    finally:
        store.close()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_p1_23_pubsub_sse_streams_live_events_for_resumed_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_WORKER_MODE", "external")
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)

    orig_store = app_mod.STORE
    orig_queue = app_mod.JOB_QUEUE
    orig_lock = app_mod.SESSION_LOCK
    orig_pubsub = app_mod.EVENT_PUBSUB

    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'resumed_sse.db'}")
    queue = InMemoryJobQueue()
    lock = InMemorySessionLock()
    bus = InMemoryPubSub()
    app_mod.set_persistence_store(store)
    app_mod.set_scale_backends(queue=queue, lock=lock, pubsub=bus)

    try:
        sess = DeliberationSession(
            problem="Resumed SSE test",
            scenario_key="qcd_k_string",
            budget_per_agent=10,
            max_generations=1,
            search_mode="standard",
            store=store,
            event_publisher=bus.publish_sync,
        )
        # Simulate prior failure (appending historical session_failed event), then clear failure_reason on resume
        sess.mark_failed("transient error")
        sess.failure_reason = None
        await sess._flush_persistence()
        app_mod.SESSIONS.clear()

        received_types: list[str] = []
        transport = httpx.ASGITransport(app=app_mod.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            async def _emit_live_after_connect() -> None:
                await asyncio.sleep(0.15)
                sess._emit("phase_changed", {"phase": "grounding_and_brainstorm", "generation": 1})
                sess.phase = PhaseId.COMPLETED
                sess._emit("session_completed", {"winning_proposal_id": None})

            emitter = asyncio.create_task(_emit_live_after_connect())
            async with client.stream("GET", f"/api/sessions/{sess.session_id}/events") as resp:
                assert resp.status_code == 200
                async for line in resp.aiter_lines():
                    if line.startswith("data: "):
                        import json

                        ev = json.loads(line[6:])
                        received_types.append(ev["event_type"])
                        if ev["event_type"] == "session_completed":
                            break
            await emitter

        assert "phase_changed" in received_types
        assert "session_completed" in received_types
    finally:
        app_mod.set_scale_backends(queue=orig_queue, lock=orig_lock, pubsub=orig_pubsub)
        app_mod.set_persistence_store(orig_store)
        await bus.close()
        store.close()
