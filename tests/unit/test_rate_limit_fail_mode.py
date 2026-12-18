"""M6: a failing distributed rate-limit backend must not silently weaken credential-guessing limits."""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from backend import app as app_module
from backend.security import SlidingWindowRateLimiter


class _DownBackend:
    def check_and_record(
        self, namespace: str, key: str, now: float, window_seconds: float, max_events: int
    ) -> bool:
        raise RuntimeError("redis down: secret-host:6379")


def _limiter(**kwargs: object) -> SlidingWindowRateLimiter:
    return SlidingWindowRateLimiter(max_events=1, window_seconds=60.0, backend=_DownBackend(), **kwargs)  # type: ignore[arg-type]


@pytest.mark.unit
def test_fail_closed_limiter_rejects_with_a_generic_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_RATE_LIMIT_FAIL_MODE", raising=False)
    limiter = _limiter(fail_closed=True)
    with pytest.raises(HTTPException) as sync_exc:
        limiter.check("1.2.3.4")
    assert sync_exc.value.status_code == 503
    assert "redis" not in str(sync_exc.value.detail).lower()
    with pytest.raises(HTTPException) as async_exc:
        asyncio.run(limiter.check_async("1.2.3.4"))
    assert async_exc.value.status_code == 503


@pytest.mark.unit
def test_default_limiter_still_falls_back_to_local_counters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_RATE_LIMIT_FAIL_MODE", raising=False)
    limiter = _limiter()
    limiter.check("1.2.3.4")  # local window allows the first event
    with pytest.raises(HTTPException) as exc:
        limiter.check("1.2.3.4")
    assert exc.value.status_code == 429


@pytest.mark.unit
@pytest.mark.parametrize(
    ("mode", "limiter_closed", "expected"),
    [("closed", False, 503), ("open", True, None), ("", True, 503), ("bogus", False, None)],
)
def test_environment_overrides_the_per_limiter_default(
    monkeypatch: pytest.MonkeyPatch, mode: str, limiter_closed: bool, expected: int | None
) -> None:
    monkeypatch.setenv("VPI_RATE_LIMIT_FAIL_MODE", mode)
    limiter = _limiter(fail_closed=limiter_closed)
    if expected is None:
        limiter.check("1.2.3.4")
    else:
        with pytest.raises(HTTPException) as exc:
            limiter.check("1.2.3.4")
        assert exc.value.status_code == expected


@pytest.mark.unit
def test_missing_redis_package_counts_as_a_backend_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def _no_redis(name: str, *args: object, **kwargs: object) -> object:
        if name == "redis":
            raise ImportError("no redis")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setenv("VPI_REDIS_URL", "redis://127.0.0.1:6379/0")
    monkeypatch.delenv("VPI_RATE_LIMIT_FAIL_MODE", raising=False)
    monkeypatch.setattr(builtins, "__import__", _no_redis)
    closed = SlidingWindowRateLimiter(max_events=5, fail_closed=True)
    with pytest.raises(HTTPException) as exc:
        closed.check("1.2.3.4")
    assert exc.value.status_code == 503
    SlidingWindowRateLimiter(max_events=5).check("1.2.3.4")  # fail-open limiter keeps working locally


@pytest.mark.unit
def test_login_and_oidc_limiters_fail_closed_by_default() -> None:
    assert app_module._LOGIN_LIMITER._fail_closed is True
    assert app_module._OIDC_LIMITER._fail_closed is True
