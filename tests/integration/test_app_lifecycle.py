"""Integration tests for FastAPI lifespan shutdown cleanup and /healthz + /readyz probes."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from backend import app as app_module
from backend.persistence import PersistenceStore


def _client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app_module.app, client=("198.51.100.7", 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_healthz_and_readyz_unauthenticated_and_degraded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orig_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'probe.db'}")
    app_module.set_persistence_store(store)
    monkeypatch.setenv("VPI_API_TOKEN", "secret-probe-token")
    try:
        async with _client() as c:
            h_resp = await c.get("/healthz")
            assert h_resp.status_code == 200
            assert h_resp.json() == {"status": "ok"}

            r_ok = await c.get("/readyz")
            assert r_ok.status_code == 200
            assert r_ok.json() == {"status": "ok"}

            monkeypatch.setattr(store, "ping", lambda: False)
            r_bad = await c.get("/readyz")
            assert r_bad.status_code == 503
            assert r_bad.json() == {"status": "degraded"}
    finally:
        app_module.set_persistence_store(orig_store)
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_lifespan_cancels_running_tasks_and_closes_store(tmp_path: Path) -> None:
    orig_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'lifespan.db'}")
    app_module.set_persistence_store(store)

    async def _sleep_forever() -> None:
        await asyncio.sleep(60.0)

    try:
        async with app_module.lifespan(app_module.app):
            # Force SQLite connection open
            assert store.ping() is True
            assert store._sqlite_conn is not None
            task = asyncio.create_task(_sleep_forever())
            app_module.SESSION_TASKS["s-life-test"] = task
            await asyncio.sleep(0)

        assert task.done() and task.cancelled()
        assert app_module.SESSION_TASKS == {}
        assert store._sqlite_conn is None
    finally:
        app_module.set_persistence_store(orig_store)
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_readyz_discloses_no_paths_and_details_are_admin_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    orig_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'detail-probe.db'}")
    app_module.set_persistence_store(store)
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.setenv("VPI_API_TOKENS", "alice:tok-alice-123:user,boss:tok-admin-789:admin")
    try:
        async with _client() as c:
            public = await c.get("/readyz")
            assert "detail-probe.db" not in public.text and str(tmp_path) not in public.text
            assert "provers" not in public.text and "storage" not in public.text

            assert (await c.get("/api/admin/readiness")).status_code == 401
            user = await c.get("/api/admin/readiness", headers={"Authorization": "Bearer tok-alice-123"})
            assert user.status_code == 403
            admin = await c.get("/api/admin/readiness", headers={"Authorization": "Bearer tok-admin-789"})
            assert admin.status_code == 200
            body = admin.json()
            assert body["storage"]["ok"] is True and "provers" in body
    finally:
        app_module.set_persistence_store(orig_store)
        store.close()
