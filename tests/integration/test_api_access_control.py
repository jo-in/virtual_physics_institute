"""Integration tests: API-token auth, cookie login, rate limiting and input bounds through the ASGI app."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from backend import app as app_module
from backend import security
from backend.app import app, set_persistence_store
from backend.persistence import PersistenceStore


def _client(host: str = "127.0.0.1") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(host, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_no_token_configured_allows_loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    async with _client("127.0.0.1") as c:
        assert (await c.get("/api/provers")).status_code == 200
    async with _client("203.0.113.9") as c:
        assert (await c.get("/api/provers")).status_code == 403
        assert (await c.post("/api/sessions", json={"problem": "x"})).status_code == 403

@pytest.mark.asyncio
@pytest.mark.integration
async def test_testclient_host_is_not_treated_as_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Starlette test-client placeholder host must not bypass the loopback-only rule."""
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    async with _client("testclient") as c:
        assert (await c.get("/api/provers")).status_code == 403


@pytest.fixture
def isolated_store(tmp_path: Path) -> Iterator[PersistenceStore]:
    """Keep login sessions out of the developer's real database."""
    prev_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'auth_sessions.db'}")
    set_persistence_store(store, clear_cache=True)
    try:
        yield store
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_token_required_bearer_and_session_cookie_login(
    monkeypatch: pytest.MonkeyPatch, isolated_store: PersistenceStore
) -> None:
    monkeypatch.setenv("VPI_API_TOKEN", "correct-horse-battery-staple")
    async with _client("203.0.113.9") as c:
        assert (await c.get("/api/provers")).status_code == 401
        assert (await c.get("/api/provers", headers={"Authorization": "Bearer wrong"})).status_code == 401
        ok = await c.get("/api/provers", headers={"Authorization": "Bearer correct-horse-battery-staple"})
        assert ok.status_code == 200

        status = (await c.get("/api/auth/status")).json()
        assert status == {"auth_required": True, "authenticated": False}
        assert (await c.post("/api/auth/login", json={"token": "nope"})).status_code == 401
        login = await c.post("/api/auth/login", json={"token": "correct-horse-battery-staple"})
        assert login.status_code == 200
        set_cookie = login.headers["set-cookie"].lower()
        assert "httponly" in set_cookie and "samesite=strict" in set_cookie
        # The browser receives an opaque session id, never the shared secret itself.
        assert "correct-horse-battery-staple" not in login.headers["set-cookie"]
        assert c.cookies.get("vpi_session") and c.cookies.get("vpi_token") is None
        # httpx stores the cookie -> cookie-authenticated call works
        assert (await c.get("/api/provers")).status_code == 200
        # Cross-origin unsafe request with cookie auth is rejected (CSRF guard)
        csrf = await c.post(
            "/api/sessions",
            json={"problem": "x", "auto_run": False},
            headers={"Origin": "https://evil.example"},
        )
        assert csrf.status_code == 403
        # Logout revokes the server-side session immediately.
        raw = c.cookies.get("vpi_session")
        assert (await c.post("/api/auth/logout")).status_code == 200
        c.cookies.set("vpi_session", raw)
        assert (await c.get("/api/provers")).status_code == 401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_legacy_raw_token_cookie_is_no_longer_accepted(
    monkeypatch: pytest.MonkeyPatch, isolated_store: PersistenceStore
) -> None:
    monkeypatch.setenv("VPI_API_TOKEN", "correct-horse-battery-staple")
    async with _client("203.0.113.9") as c:
        c.cookies.set("vpi_token", "correct-horse-battery-staple")
        assert (await c.get("/api/provers")).status_code == 401
        c.cookies.clear()
        c.cookies.set("vpi_session", "correct-horse-battery-staple")  # a token is not a session id
        assert (await c.get("/api/provers")).status_code == 401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_session_creation_rate_limited_and_inputs_bounded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.setattr(security, "SESSION_CREATION_LIMITER", security.SlidingWindowRateLimiter(max_events=5))  # invalid attempts count too
    prev_store = app_module.STORE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'acl_test.db'}")
    set_persistence_store(test_store, clear_cache=True)
    try:
        async with _client("127.0.0.1") as c:
            assert (await c.get("/api/sessions", params={"limit": 100000})).status_code == 422
            assert (await c.get("/api/sessions", params={"limit": 0})).status_code == 422
            assert (await c.post("/api/sessions", json={"problem": ""})).status_code == 422
            assert (await c.post("/api/sessions", json={"problem": "x" * 4001})).status_code == 422
            bad_url = await c.post(
                "/api/sessions",
                json={"problem": "x", "llm_config": {"provider": "openai", "base_url": "https://169.254.169.254"}},
            )
            assert bad_url.status_code == 422
            body = {"problem": "Derive SU(N) k-string scaling", "auto_run": False}
            assert (await c.post("/api/sessions", json=body)).status_code == 200
            assert (await c.post("/api/sessions", json=body)).status_code == 200
            assert (await c.post("/api/sessions", json=body)).status_code == 429
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_invalid_session_id_rejected_with_422(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    async with _client("127.0.0.1") as c:
        for bad_id in ("not-a-valid-id", "UPPERCASE12", "short", "abc123;drop"):
            assert (await c.get(f"/api/sessions/{bad_id}")).status_code == 422
            assert (await c.post(f"/api/sessions/{bad_id}/advance")).status_code == 422
            assert (await c.post(f"/api/sessions/{bad_id}/cancel")).status_code == 422
            assert (await c.get(f"/api/sessions/{bad_id}/report.md")).status_code == 422


@pytest.mark.asyncio
@pytest.mark.integration
async def test_proxy_headers_rejected_when_no_token_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    async with _client("127.0.0.1") as c:
        r_xff = await c.get("/api/provers", headers={"X-Forwarded-For": "203.0.113.5"})
        r_fwd = await c.get("/api/provers", headers={"Forwarded": "for=203.0.113.5"})
    assert r_xff.status_code == 403
    assert r_fwd.status_code == 403


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cookie_secure_and_hsts_headers(
    monkeypatch: pytest.MonkeyPatch, isolated_store: PersistenceStore
) -> None:
    monkeypatch.setenv("VPI_API_TOKEN", "proxy-tls-secret")
    monkeypatch.setenv("VPI_COOKIE_SECURE", "true")
    async with _client("127.0.0.1") as c:
        login = await c.post("/api/auth/login", json={"token": "proxy-tls-secret"})
        assert login.status_code == 200
        assert "secure" in login.headers["set-cookie"].lower()
        assert login.headers.get("strict-transport-security") == "max-age=31536000; includeSubDomains"

    monkeypatch.setenv("VPI_COOKIE_SECURE", "auto")
    async with _client("127.0.0.1") as c:
        http_resp = await c.get("/healthz")
        assert "strict-transport-security" not in http_resp.headers

    https_transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    async with httpx.AsyncClient(transport=https_transport, base_url="https://localhost") as https_c:
        https_resp = await https_c.get("/healthz")
        assert https_resp.headers.get("strict-transport-security") == "max-age=31536000; includeSubDomains"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_production_env_disables_docs_unless_explicitly_enabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VPI_ENV", "production")
    monkeypatch.delenv("VPI_ENABLE_DOCS", raising=False)
    prod_app = app_module.create_app()
    assert prod_app.docs_url is None and prod_app.redoc_url is None and prod_app.openapi_url is None

    async with _client("127.0.0.1") as c:
        assert (await c.get("/docs")).status_code == 404
        assert (await c.get("/redoc")).status_code == 404
        assert (await c.get("/openapi.json")).status_code == 404

    monkeypatch.setenv("VPI_ENABLE_DOCS", "1")
    async with _client("127.0.0.1") as c:
        assert (await c.get("/docs")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.integration
async def test_trust_proxy_headers_uses_forwarded_ip_for_rate_limiting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("VPI_API_TOKEN", "limiter-secret")
    monkeypatch.setenv("VPI_TRUST_PROXY_HEADERS", "1")
    monkeypatch.setattr(
        security, "SESSION_CREATION_LIMITER", security.SlidingWindowRateLimiter(max_events=1)
    )
    prev_store = app_module.STORE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'proxy_limit.db'}")
    set_persistence_store(test_store, clear_cache=True)
    headers_a = {
        "Authorization": "Bearer limiter-secret",
        "X-Forwarded-For": "10.0.0.1, 198.51.100.10",
    }
    headers_b = {
        "Authorization": "Bearer limiter-secret",
        "X-Forwarded-For": "198.51.100.11",
    }
    try:
        async with _client("127.0.0.1") as c:
            assert (
                await c.post("/api/sessions", json={"problem": "p1", "auto_run": False}, headers=headers_a)
            ).status_code == 200
            assert (
                await c.post("/api/sessions", json={"problem": "p2", "auto_run": False}, headers=headers_a)
            ).status_code == 429
            assert (
                await c.post("/api/sessions", json={"problem": "p3", "auto_run": False}, headers=headers_b)
            ).status_code == 200
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_p0_7_bearer_auth_failures_are_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VPI_API_TOKEN", "real-secret-token")
    monkeypatch.setattr(
        security,
        "BEARER_AUTH_FAILURE_LIMITER",
        security.SlidingWindowRateLimiter(max_events=2, namespace="bearer_auth_fail", fail_closed=True),
    )
    # Valid tokens from a clean IP are never penalized by the failure limiter
    async with _client("127.0.0.2") as clean_client:
        for _ in range(4):
            assert (
                await clean_client.get("/api/presets", headers={"Authorization": "Bearer real-secret-token"})
            ).status_code == 200

    async with _client("127.0.0.1") as c:
        assert (await c.get("/api/presets", headers={"Authorization": "Bearer wrong1"})).status_code == 401
        assert (await c.get("/api/presets", headers={"Authorization": "Bearer wrong2"})).status_code == 401
        resp = await c.get("/api/presets", headers={"Authorization": "Bearer wrong3"})
        assert resp.status_code == 429
        # P0-16: Once locked out, even presenting the real token from the same IP is blocked before verification
        assert (await c.get("/api/presets", headers={"Authorization": "Bearer real-secret-token"})).status_code == 429


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    "header_name,header_val",
    [
        ("X-Real-IP", "203.0.113.5"),
        ("X-Forwarded-Host", "evil.example.com"),
        ("X-Forwarded-Proto", "https"),
        ("CF-Connecting-IP", "203.0.113.9"),
    ],
)
async def test_p0_7_unauthenticated_loopback_rejects_all_proxy_headers(
    monkeypatch: pytest.MonkeyPatch, header_name: str, header_val: str
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    async with _client("127.0.0.1") as c:
        resp = await c.get("/api/presets", headers={header_name: header_val})
        assert resp.status_code == 403

