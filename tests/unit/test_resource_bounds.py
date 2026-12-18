"""Unit tests for resource bounds: SESSIONS LRU, bounded SSE queues, and rate limiter pruning."""

from __future__ import annotations

import pytest

from backend import app as app_module
from backend import security
from backend.orchestrator import DeliberationSession, TooManySubscribersError


def _make_light_session() -> DeliberationSession:
    return DeliberationSession(
        problem="Derive SU(N) k-string scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=8,
        max_generations=1,
        store=None,
        pace_seconds=0.0,
        persist_initial=False,
    )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_sessions_lru_evicts_oldest_idle_and_skips_locked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_MAX_CACHED_SESSIONS", "2")
    app_module.SESSIONS.clear()
    app_module.SESSION_TASKS.clear()
    try:
        s1 = _make_light_session()
        s2 = _make_light_session()
        s3 = _make_light_session()

        app_module._cache_session(s1.session_id, s1)
        app_module._cache_session(s2.session_id, s2)
        # Touch s1 so s2 becomes the LRU entry
        assert app_module._get_or_restore_session(s1.session_id) is s1

        app_module._cache_session(s3.session_id, s3)
        assert s2.session_id not in app_module.SESSIONS
        assert list(app_module.SESSIONS.keys()) == [s1.session_id, s3.session_id]

        # Lock s1 so s1 cannot be evicted; adding s4 evicts s3 instead
        await s1._lock.acquire()
        try:
            s4 = _make_light_session()
            app_module._cache_session(s4.session_id, s4)
            assert s1.session_id in app_module.SESSIONS
            assert s4.session_id in app_module.SESSIONS
            assert s3.session_id not in app_module.SESSIONS
        finally:
            s1._lock.release()
    finally:
        app_module.SESSIONS.clear()
        app_module.SESSION_TASKS.clear()


@pytest.mark.unit
def test_sse_queue_bounded_drops_slow_subscriber_and_enforces_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_MAX_SSE_PER_SESSION", "2")
    session = _make_light_session()

    q_slow = session.subscribe(maxsize=2)
    q_fast = session.subscribe(maxsize=2)
    assert len(session._subscribers) == 2

    with pytest.raises(TooManySubscribersError):
        session.subscribe(maxsize=2)

    for i in range(3):
        session._emit("test_ev", {"i": i})
        assert q_fast.get_nowait().payload["i"] == i

    # q_slow overflowed on the 3rd event (maxsize=2) and was cleanly dropped
    assert q_slow not in session._subscribers
    assert q_fast in session._subscribers
    assert q_slow.qsize() == 2


@pytest.mark.unit
def test_rate_limiter_prunes_expired_buckets_and_enforces_max_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_now = 100.0
    monkeypatch.setattr(security.time, "monotonic", lambda: fake_now)

    limiter = security.SlidingWindowRateLimiter(
        max_events=5,
        window_seconds=10.0,
        max_keys=4,
        prune_every=2,
    )

    for i in range(4):
        limiter.check(f"client-{i}")
    assert len(limiter._events) == 4

    # Advance past window and add a new key -> expired buckets are pruned
    fake_now = 115.0
    limiter.check("fresh-client")
    assert list(limiter._events.keys()) == ["fresh-client"]

    # Fill beyond max_keys within active window -> size never exceeds max_keys
    for i in range(10):
        limiter.check(f"burst-{i}")
    assert len(limiter._events) <= 4
