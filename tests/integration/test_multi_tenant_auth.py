"""Integration tests for multi-user token ownership isolation and live resume credential guards."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from backend import app as app_module
from backend.app import app, set_persistence_store
from backend.persistence import PersistenceStore


def _client(host: str = "203.0.113.20") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(host, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_multi_token_users_cannot_access_each_others_sessions_and_admin_can(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.setenv(
        "VPI_API_TOKENS",
        "alice:tok-alice-123:user,bob:tok-bob-456:user,boss:tok-admin-789:admin",
    )
    prev_store = app_module.STORE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'tenant.db'}")
    set_persistence_store(test_store, clear_cache=True)

    alice_h = {"Authorization": "Bearer tok-alice-123"}
    bob_h = {"Authorization": "Bearer tok-bob-456"}
    admin_h = {"Authorization": "Bearer tok-admin-789"}

    try:
        async with _client() as c:
            create_resp = await c.post(
                "/api/sessions",
                json={"problem": "Alice private problem", "auto_run": False},
                headers=alice_h,
            )
            assert create_resp.status_code == 200
            snap = create_resp.json()
            assert snap["owner_id"] == "alice"
            sid = snap["session_id"]

            # Bob cannot list or touch Alice's session
            bob_list = await c.get("/api/sessions", headers=bob_h)
            assert bob_list.status_code == 200
            assert bob_list.json()["sessions"] == []

            assert (await c.get(f"/api/sessions/{sid}", headers=bob_h)).status_code == 403
            assert (await c.post(f"/api/sessions/{sid}/advance", headers=bob_h)).status_code == 403
            assert (await c.post(f"/api/sessions/{sid}/cancel", headers=bob_h)).status_code == 403
            assert (
                await c.post(
                    f"/api/sessions/{sid}/fork",
                    json={"parent_node_id": "root", "branch_directive": "x"},
                    headers=bob_h,
                )
            ).status_code == 403
            assert (
                await c.post(
                    f"/api/sessions/{sid}/directive",
                    json={"directive": "hijack"},
                    headers=bob_h,
                )
            ).status_code == 403
            assert (await c.get(f"/api/sessions/{sid}/report.md", headers=bob_h)).status_code == 403
            assert (await c.get(f"/api/sessions/{sid}/events", headers=bob_h)).status_code == 403

            # Alice sees and accesses her own session
            alice_list = await c.get("/api/sessions", headers=alice_h)
            assert [s["session_id"] for s in alice_list.json()["sessions"]] == [sid]
            assert (await c.get(f"/api/sessions/{sid}", headers=alice_h)).status_code == 200

            # Admin can list and read across tenants
            admin_list = await c.get("/api/sessions", headers=admin_h)
            assert [s["session_id"] for s in admin_list.json()["sessions"]] == [sid]
            assert (await c.get(f"/api/sessions/{sid}", headers=admin_h)).status_code == 200

            # Cookie login with a multi-token populates user_id and role in auth/status
            login = await c.post("/api/auth/login", json={"token": "tok-alice-123"})
            assert login.status_code == 200
            st = (await c.get("/api/auth/status")).json()
            assert st == {
                "auth_required": True,
                "authenticated": True,
                "user_id": "alice",
                "role": "user",
            }
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_resume_rejects_client_key_live_session_when_server_keys_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    prev_store = app_module.STORE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'resume_keys.db'}")
    set_persistence_store(test_store, clear_cache=True)

    try:
        async with _client("127.0.0.1") as c:
            resp = await c.post(
                "/api/sessions",
                json={
                    "problem": "Live OpenAI custom session",
                    "scenario_key": "custom",
                    "auto_run": False,
                    "llm_config": {
                        "provider": "openai",
                        "model": "gpt-4o",
                        "api_key": "sk-client-ephemeral-key",
                    },
                },
            )
            assert resp.status_code == 200
            sid = resp.json()["session_id"]

            # Simulate server restart (evict in-memory object; redacted DB lacks client key)
            app_module.SESSIONS.clear()

            blocked = await c.post(f"/api/sessions/{sid}/resume?auto_run=true")
            assert blocked.status_code == 409
            assert "client-supplied API keys" in blocked.json()["detail"]
            assert "OPENAI_API_KEY" in blocked.json()["detail"]

            # Once server-managed credential is available, resume succeeds
            monkeypatch.setenv("OPENAI_API_KEY", "sk-server-managed-key")
            ok = await c.post(f"/api/sessions/{sid}/resume?auto_run=false")
            assert ok.status_code == 200
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_fork_errors_return_fixed_messages_not_exception_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.setenv("VPI_API_TOKENS", "alice:tok-alice-123:user")
    prev_store = app_module.STORE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'fork-errors.db'}")
    set_persistence_store(test_store, clear_cache=True)
    headers = {"Authorization": "Bearer tok-alice-123"}
    body = {"parent_node_id": "root", "branch_directive": "x"}
    try:
        async with _client() as c:
            sid = (
                await c.post("/api/sessions", json={"problem": "p", "auto_run": False}, headers=headers)
            ).json()["session_id"]
            session = app_module.SESSIONS[sid]

            async def _runtime_failure(**_: object) -> None:
                raise RuntimeError("provider said: key sk-LEAK-123 invalid at https://internal.example/v1")

            async def _missing_parent(**_: object) -> None:
                raise KeyError("node-/srv/private/path")

            monkeypatch.setattr(session, "fork_from_checkpoint", _runtime_failure)
            resp = await c.post(f"/api/sessions/{sid}/fork", json=body, headers=headers)
            assert resp.status_code == 502
            assert "sk-LEAK" not in resp.text and "internal.example" not in resp.text

            monkeypatch.setattr(session, "fork_from_checkpoint", _missing_parent)
            resp = await c.post(f"/api/sessions/{sid}/fork", json=body, headers=headers)
            assert resp.status_code == 404
            assert "/srv/private" not in resp.text
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        test_store.close()
