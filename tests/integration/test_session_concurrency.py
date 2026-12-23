"""Integration tests for concurrent /advance conflict handling and /cancel endpoint."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from backend import app as app_module
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore


def _client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app_module.app, client=("127.0.0.1", 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_concurrent_advance_during_auto_run_returns_409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    orig_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'concurrency.db'}")
    app_module.set_persistence_store(store)

    session = DeliberationSession(
        problem="Derive SU(N) k-string scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=10,
        max_generations=1,
        store=store,
        pace_seconds=0.0,
    )
    app_module._cache_session(session.session_id, session)

    gate = asyncio.Event()

    async def _slow_run_all() -> None:
        await gate.wait()

    monkeypatch.setattr(session, "run_all", _slow_run_all)
    task = app_module._start_run_task(session.session_id, session)
    await asyncio.sleep(0)

    try:
        async with _client() as c:
            resp = await c.post(f"/api/sessions/{session.session_id}/advance")
        assert resp.status_code == 409
        assert "actively auto-running" in resp.json()["detail"]
    finally:
        gate.set()
        await asyncio.wait({task}, timeout=2.0)
        app_module.set_persistence_store(orig_store)
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cancel_endpoint_stops_running_session_flushes_and_evicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    orig_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'cancel.db'}")
    app_module.set_persistence_store(store)

    session = DeliberationSession(
        problem="Derive SU(N) k-string scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=10,
        max_generations=1,
        store=store,
        pace_seconds=0.0,
    )
    app_module._cache_session(session.session_id, session)

    async def _blocked_run_all() -> None:
        await asyncio.sleep(30.0)

    monkeypatch.setattr(session, "run_all", _blocked_run_all)
    task = app_module._start_run_task(session.session_id, session)
    await asyncio.sleep(0)

    try:
        async with _client() as c:
            resp = await c.post(f"/api/sessions/{session.session_id}/cancel")
        assert resp.status_code == 200
        data = resp.json()
        assert data["cancelled"] is True
        assert data["was_running"] is True
        assert task.done()
        assert session.session_id not in app_module.SESSION_TASKS
        assert session.session_id not in app_module.SESSIONS

        restored = DeliberationSession.restore_from_store(session.session_id, store)
        assert restored is not None
        assert restored.failure_reason == "Cancelled by Seminar Chair"
        assert any(ev.event_type == "session_cancelled" for ev in restored.events)
    finally:
        app_module.set_persistence_store(orig_store)
        store.close()
