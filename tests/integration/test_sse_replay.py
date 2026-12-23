"""SSE replay: every event carries an ``id:`` (its seq) and ``Last-Event-ID`` resumes after it."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
import pytest

from backend import app as app_module
from backend.app import app
from backend.orchestrator import DeliberationSession


def _client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


def _ids(body: str) -> list[int]:
    return [int(m) for m in re.findall(r"^id: (\d+)$", body, flags=re.MULTILINE)]


@pytest.fixture(autouse=True)
def _registry(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    app_module.SESSIONS.clear()
    yield
    app_module.SESSIONS.clear()


def _failed_session(n_events: int = 4) -> DeliberationSession:
    """A session whose stream terminates right after replay (it carries a failure)."""
    s = DeliberationSession(
        problem="Derive SU(N) k-string scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=25,
        pace_seconds=0.0,
    )
    for i in range(n_events - 1):
        s.add_directive(f"directive {i}")
    s.mark_failed("test failure")
    app_module.SESSIONS[s.session_id] = s
    return s


@pytest.mark.asyncio
@pytest.mark.integration
async def test_events_carry_ids_equal_to_seq() -> None:
    s = _failed_session(4)
    async with _client() as c:
        resp = await c.get(f"/api/sessions/{s.session_id}/events")
    assert resp.status_code == 200
    assert _ids(resp.text) == [1, 2, 3, 4]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_last_event_id_resumes_after_that_event() -> None:
    s = _failed_session(5)
    async with _client() as c:
        resp = await c.get(f"/api/sessions/{s.session_id}/events", headers={"Last-Event-ID": "3"})
    assert _ids(resp.text) == [4, 5]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_last_event_id_beyond_log_and_garbage_values() -> None:
    s = _failed_session(3)
    async with _client() as c:
        ahead = await c.get(f"/api/sessions/{s.session_id}/events", headers={"Last-Event-ID": "99"})
        garbage = await c.get(f"/api/sessions/{s.session_id}/events", headers={"Last-Event-ID": "nope"})
    assert _ids(ahead.text) == []
    assert _ids(garbage.text) == [1, 2, 3]  # invalid header falls back to a full replay


@pytest.mark.asyncio
@pytest.mark.integration
async def test_live_events_after_reconnect_are_not_duplicated() -> None:
    s = DeliberationSession(
        problem="Derive SU(N) k-string scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=25,
        pace_seconds=0.0,
    )
    s.add_directive("one")
    s.add_directive("two")  # seq 1, 2 already logged before the client reconnects
    app_module.SESSIONS[s.session_id] = s

    async def _stream() -> str:
        async with _client() as c:
            resp = await c.get(f"/api/sessions/{s.session_id}/events", headers={"Last-Event-ID": "1"})
            return resp.text

    task = asyncio.create_task(_stream())
    for _ in range(100):  # wait until the handler has subscribed to the live queue
        await asyncio.sleep(0.01)
        if s._subscribers:
            break
    assert s._subscribers, "stream never subscribed"

    s.add_directive("three")  # seq 3 is delivered live
    s.mark_failed("done")  # seq 4 terminates the stream
    body = await asyncio.wait_for(task, timeout=5.0)

    assert _ids(body) == [2, 3, 4]
    assert not s._subscribers  # the subscription is released when the stream ends
