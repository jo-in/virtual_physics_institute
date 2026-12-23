"""Integration tests for Phase 3.4 app hardening: admin RBAC, uncached probe, lock exclusion, and external cancel/credential guards."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from backend import app as app_mod
from backend.persistence import PersistenceStore
from backend.schemas import PhaseId
from backend.security import SESSION_CREATION_LIMITER
from backend.worker import InMemoryJobQueue, InMemorySessionLock


@pytest.fixture(autouse=True)
def _clear_rate_limiter() -> None:
    SESSION_CREATION_LIMITER._events.clear()


def _client(host: str = "203.0.113.20") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app_mod.app, client=(host, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_admin_only_endpoints_reject_non_admin_and_allow_admin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.setenv(
        "VPI_API_TOKENS",
        "alice:tok-alice-123:user,boss:tok-admin-789:admin",
    )
    prev_store = app_mod.STORE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'rbac.db'}")
    app_mod.set_persistence_store(test_store, clear_cache=True)

    user_h = {"Authorization": "Bearer tok-alice-123"}
    admin_h = {"Authorization": "Bearer tok-admin-789"}
    researcher_payload = {
        "agent_id": "guest_proposer",
        "name": "Dr. Guest",
        "role_title": "Visiting Proposer",
        "specialty": "Perturbation theory",
        "role": "proposer",
        "initials": "DG",
    }
    project_payload = {
        "title": "Gauge Anomaly Study",
        "core_question": "Does the chiral anomaly cancel?",
    }

    try:
        async with _client() as c:
            assert (
                await c.post("/api/researchers", json=researcher_payload, headers=user_h)
            ).status_code == 403
            assert (
                await c.delete("/api/researchers/guest_proposer", headers=user_h)
            ).status_code == 403
            assert (
                await c.post("/api/researchers/restore-defaults", headers=user_h)
            ).status_code == 403
            assert (
                await c.post("/api/projects", json=project_payload, headers=user_h)
            ).status_code == 403

            # Admin succeeds on all four endpoints
            assert (
                await c.post("/api/researchers", json=researcher_payload, headers=admin_h)
            ).status_code == 200
            assert (
                await c.delete("/api/researchers/guest_proposer", headers=admin_h)
            ).status_code == 200
            assert (
                await c.post("/api/researchers/restore-defaults", headers=admin_h)
            ).status_code == 200
            assert (
                await c.post("/api/projects", json=project_payload, headers=admin_h)
            ).status_code == 200
    finally:
        app_mod.set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_unauthorized_probe_of_uncached_session_does_not_populate_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.setenv(
        "VPI_API_TOKENS",
        "alice:tok-alice-123:user,bob:tok-bob-456:user",
    )
    prev_store = app_mod.STORE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'uncached_probe.db'}")
    app_mod.set_persistence_store(test_store, clear_cache=True)

    alice_h = {"Authorization": "Bearer tok-alice-123"}
    bob_h = {"Authorization": "Bearer tok-bob-456"}

    try:
        async with _client() as c:
            create_resp = await c.post(
                "/api/sessions",
                json={"problem": "Alice uncached session", "auto_run": False},
                headers=alice_h,
            )
            assert create_resp.status_code == 200
            sid = create_resp.json()["session_id"]

            # Evict from in-memory cache so Bob probes an uncached persisted session
            app_mod.SESSIONS.clear()
            assert sid not in app_mod.SESSIONS

            probe_resp = await c.get(f"/api/sessions/{sid}", headers=bob_h)
            assert probe_resp.status_code == 403
            assert sid not in app_mod.SESSIONS
    finally:
        app_mod.set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_mcts_rollout_and_fork_return_409_when_session_lock_held(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)

    prev_store = app_mod.STORE
    prev_lock = app_mod.SESSION_LOCK
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'lock_409.db'}")
    lock = InMemorySessionLock()
    app_mod.set_persistence_store(test_store, clear_cache=True)
    app_mod.set_scale_backends(lock=lock)

    try:
        async with _client("127.0.0.1") as c:
            create_resp = await c.post(
                "/api/sessions",
                json={"problem": "Lock contention test", "auto_run": False},
            )
            assert create_resp.status_code == 200
            sid = create_resp.json()["session_id"]

            assert await lock.acquire(sid, "worker-1", ttl_seconds=30.0) is True
            try:
                rollout_resp = await c.post(
                    f"/api/sessions/{sid}/mcts-rollout",
                    json={"rollouts": 1},
                )
                assert rollout_resp.status_code == 409

                fork_resp = await c.post(
                    f"/api/sessions/{sid}/fork",
                    json={"parent_node_id": "root", "branch_directive": "Explore limit"},
                )
                assert fork_resp.status_code == 409
            finally:
                await lock.release(sid, "worker-1")
    finally:
        app_mod.set_scale_backends(lock=prev_lock)
        app_mod.set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_external_mode_create_session_with_client_key_and_missing_env_returns_409(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VPI_WORKER_MODE", "external")
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    prev_store = app_mod.STORE
    prev_queue = app_mod.JOB_QUEUE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'ext_cred.db'}")
    queue = InMemoryJobQueue()
    app_mod.set_persistence_store(test_store, clear_cache=True)
    app_mod.set_scale_backends(queue=queue)

    try:
        async with _client("127.0.0.1") as c:
            resp = await c.post(
                "/api/sessions",
                json={
                    "problem": "Live OpenAI external auto-run",
                    "scenario_key": "custom",
                    "auto_run": True,
                    "llm_config": {
                        "provider": "openai",
                        "model": "gpt-4o-mini",
                        "api_key": "sk-client-ephemeral-secret",
                    },
                },
            )
            assert resp.status_code == 409
            assert await queue.pending_count() == 0
    finally:
        app_mod.set_scale_backends(queue=prev_queue)
        app_mod.set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_external_mode_cancel_while_worker_holds_lock_avoids_db_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VPI_WORKER_MODE", "external")
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)

    prev_store = app_mod.STORE
    prev_queue = app_mod.JOB_QUEUE
    prev_lock = app_mod.SESSION_LOCK
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'ext_cancel.db'}")
    queue = InMemoryJobQueue()
    lock = InMemorySessionLock()
    app_mod.set_persistence_store(test_store, clear_cache=True)
    app_mod.set_scale_backends(queue=queue, lock=lock)

    try:
        async with _client("127.0.0.1") as c:
            resp = await c.post(
                "/api/sessions",
                json={"problem": "External cancel test", "auto_run": False},
            )
            assert resp.status_code == 200
            sid = resp.json()["session_id"]

            before_rec = test_store.load_session_record(sid)
            assert before_rec is not None
            before_events = test_store.load_events(sid)

            assert await lock.acquire(sid, "worker-active", ttl_seconds=30.0) is True
            try:
                cancel_resp = await c.post(f"/api/sessions/{sid}/cancel")
                assert cancel_resp.status_code == 200
                body = cancel_resp.json()
                assert body["cancelled"] is True
                assert body["was_running"] is True
                assert await queue.is_cancelled(sid) is True

                # API node must not have mutated DB phase/events while worker holds the lock
                after_rec = test_store.load_session_record(sid)
                assert after_rec is not None
                assert after_rec["phase"] != PhaseId.COMPLETED.value
                assert after_rec["state"].get("failure_reason") is None
                assert len(test_store.load_events(sid)) == len(before_events)
            finally:
                await lock.release(sid, "worker-active")
    finally:
        app_mod.set_scale_backends(queue=prev_queue, lock=prev_lock)
        app_mod.set_persistence_store(prev_store, clear_cache=True)
        test_store.close()
