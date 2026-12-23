"""Cost-abuse limits (M1): concurrent auto-run caps and the server-side USD budget ceiling."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from backend import app as app_module
from backend import security
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.worker import InMemoryJobQueue

ALICE = {"Authorization": "Bearer secretA-0123456789abcdef"}
BOB = {"Authorization": "Bearer secretB-0123456789abcdef"}


def _client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app_module.app, client=("127.0.0.1", 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.fixture
async def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[asyncio.Event]:
    """Isolated store, two users, and auto-runs that stay 'active' until the gate opens."""
    monkeypatch.setenv(
        "VPI_API_TOKENS", "alice:secretA-0123456789abcdef:user,bob:secretB-0123456789abcdef:user"
    )
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_WORKER_MODE", raising=False)
    monkeypatch.setattr(
        security, "SESSION_CREATION_LIMITER", security.SlidingWindowRateLimiter(max_events=1000)
    )
    prev_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'limits.db'}")
    app_module.set_persistence_store(store, clear_cache=True)
    opened = asyncio.Event()

    async def _gated_run_all(self: DeliberationSession) -> None:
        await opened.wait()

    monkeypatch.setattr(DeliberationSession, "run_all", _gated_run_all)
    try:
        yield opened
    finally:
        opened.set()
        tasks = list(app_module.SESSION_TASKS.values())
        if tasks:
            await asyncio.wait(tasks, timeout=2.0)
        app_module.set_persistence_store(prev_store, clear_cache=True)
        store.close()


async def _create(c: httpx.AsyncClient, headers: dict[str, str], **extra: object) -> httpx.Response:
    return await c.post("/api/sessions", json={"problem": "cost test", **extra}, headers=headers)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_per_principal_cap_returns_429_without_blocking_other_users(
    gate: asyncio.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_PER_USER", "1")
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_GLOBAL", "10")
    async with _client() as c:
        assert (await _create(c, ALICE)).status_code == 200
        refused = await _create(c, ALICE)
        assert refused.status_code == 429
        assert refused.headers["retry-after"] == "30"
        assert (await _create(c, BOB)).status_code == 200  # another principal is unaffected
        # Sessions created without auto_run never count against the cap.
        assert (await _create(c, ALICE, auto_run=False)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.integration
async def test_global_cap_returns_429_for_every_principal(
    gate: asyncio.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_PER_USER", "10")
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_GLOBAL", "2")
    async with _client() as c:
        assert (await _create(c, ALICE)).status_code == 200
        assert (await _create(c, BOB)).status_code == 200
        assert (await _create(c, ALICE)).status_code == 429
        assert (await _create(c, BOB)).status_code == 429


@pytest.mark.asyncio
@pytest.mark.integration
async def test_capacity_is_released_when_a_run_finishes(
    gate: asyncio.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_PER_USER", "1")
    async with _client() as c:
        assert (await _create(c, ALICE)).status_code == 200
        assert (await _create(c, ALICE)).status_code == 429
        gate.set()
        await asyncio.wait(list(app_module.SESSION_TASKS.values()), timeout=2.0)
        await asyncio.sleep(0)  # let the done-callback run
        assert app_module.SESSION_TASK_OWNERS == {}
        assert (await _create(c, ALICE)).status_code == 200


@pytest.mark.asyncio
@pytest.mark.integration
async def test_resume_with_auto_run_respects_the_cap(
    gate: asyncio.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_PER_USER", "1")
    async with _client() as c:
        first = (await _create(c, ALICE, auto_run=False)).json()["session_id"]
        second = (await _create(c, ALICE, auto_run=False)).json()["session_id"]
        assert (await c.post(f"/api/sessions/{first}/resume?auto_run=true", headers=ALICE)).status_code == 200
        blocked = await c.post(f"/api/sessions/{second}/resume?auto_run=true", headers=ALICE)
        assert blocked.status_code == 429


@pytest.mark.asyncio
@pytest.mark.integration
async def test_external_worker_mode_caps_the_job_backlog(
    gate: asyncio.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_WORKER_MODE", "external")
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_GLOBAL", "1")
    monkeypatch.setattr(app_module, "JOB_QUEUE", InMemoryJobQueue())
    async with _client() as c:
        assert (await _create(c, ALICE)).status_code == 200
        assert await app_module.JOB_QUEUE.pending_count() == 1
        assert (await _create(c, BOB)).status_code == 429
        assert await app_module.JOB_QUEUE.pending_count() == 1


@pytest.mark.asyncio
@pytest.mark.integration
async def test_usd_budget_default_and_maximum_are_applied_server_side(
    gate: asyncio.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_DEFAULT_MAX_USD_BUDGET", "3")
    monkeypatch.setenv("VPI_MAX_USD_BUDGET", "20")
    async with _client() as c:
        omitted = (await _create(c, ALICE, auto_run=False)).json()["session_id"]
        within = (await _create(c, ALICE, auto_run=False, max_usd_budget=5)).json()["session_id"]
        above = (await _create(c, ALICE, auto_run=False, max_usd_budget=500)).json()["session_id"]
    ceiling = {sid: app_module.SESSIONS[sid].budget.max_usd_budget for sid in (omitted, within, above)}
    assert ceiling == {omitted: 3.0, within: 5.0, above: 20.0}


@pytest.mark.asyncio
@pytest.mark.integration
async def test_login_answers_503_when_the_shared_rate_limit_backend_is_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Down:
        def check_and_record(self, *args: object) -> bool:
            raise RuntimeError("redis down")

    monkeypatch.delenv("VPI_RATE_LIMIT_FAIL_MODE", raising=False)
    monkeypatch.setenv("VPI_API_TOKEN", "correct-horse-battery-staple")
    monkeypatch.setattr(app_module._LOGIN_LIMITER, "_backend", _Down())
    async with _client() as c:
        resp = await c.post("/api/auth/login", json={"token": "correct-horse-battery-staple"})
    assert resp.status_code == 503
    assert "set-cookie" not in resp.headers
    assert resp.json() == {"detail": "Service temporarily unavailable"}
