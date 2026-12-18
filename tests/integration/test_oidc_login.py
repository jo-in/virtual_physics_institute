"""Integration tests: OIDC login (Authorization Code + PKCE) with opaque server-side sessions.

A fake identity provider is emulated in-process with `httpx.MockTransport`: discovery, JWKS and token
endpoints are served from a freshly generated RSA key, so ID-token signature validation is real.
"""

from __future__ import annotations

import base64
import hashlib
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
import pytest_asyncio
from cryptography.hazmat.primitives.asymmetric import rsa

from backend import app as app_module
from backend import oidc
from backend.app import app, set_persistence_store
from backend.auth_sessions import AuthSessionStore
from backend.persistence import PersistenceStore
from backend.security import Principal, SlidingWindowRateLimiter

ISSUER = "https://idp.example.com/realms/vpi"
CLIENT_ID = "vpi-web"
REDIRECT_URI = "https://test/api/auth/oidc/callback"
KID = "key-1"


class FakeIdP:
    """Serves discovery, JWKS and token endpoints; tests register id_tokens per authorization code."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.codes: dict[str, str] = {}
        self.token_requests: list[dict[str, str]] = []
        self.token_auth_headers: list[str] = []

    def jwks(self) -> dict[str, Any]:
        jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
        return {"keys": [{**jwk, "kid": KID, "use": "sig", "alg": "RS256"}]}

    def sign(self, claims: dict[str, Any], *, key: Any = None, alg: str = "RS256", kid: str | None = KID) -> str:
        headers = {"kid": kid} if kid else {}
        return jwt.encode(claims, key or self.key, algorithm=alg, headers=headers)

    def claims(self, nonce: str, **overrides: Any) -> dict[str, Any]:
        now = int(time.time())
        base: dict[str, Any] = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "user-123",
            "iat": now,
            "exp": now + 300,
            "nonce": nonce,
            "groups": ["physicists"],
        }
        base.update(overrides)
        return base

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
                    "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
                    "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
                    "code_challenge_methods_supported": ["S256"],
                },
            )
        if path.endswith("/certs"):
            return httpx.Response(200, json=self.jwks())
        if path.endswith("/token"):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_requests.append(form)
            self.token_auth_headers.append(request.headers.get("authorization", ""))
            id_token = self.codes.get(form.get("code", ""))
            if id_token is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"id_token": id_token, "token_type": "Bearer"})
        return httpx.Response(404)


@pytest.fixture(scope="module")
def idp() -> FakeIdP:
    return FakeIdP()


@pytest.fixture
def oidc_env(
    monkeypatch: pytest.MonkeyPatch, idp: FakeIdP, tmp_path: Path
) -> Iterator[FakeIdP]:
    idp.codes.clear()
    idp.token_requests.clear()
    idp.token_auth_headers.clear()
    for name in ("VPI_API_TOKEN", "VPI_API_TOKENS", "VPI_OIDC_ALLOWED_GROUPS", "VPI_OIDC_ADMIN_GROUPS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VPI_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("VPI_OIDC_CLIENT_ID", CLIENT_ID)
    monkeypatch.setenv("VPI_OIDC_CLIENT_SECRET", "s3cret")
    monkeypatch.setenv("VPI_OIDC_REDIRECT_URI", REDIRECT_URI)
    monkeypatch.setenv("VPI_OIDC_ADMIN_GROUPS", "vpi-admins")
    monkeypatch.setattr(oidc, "HTTP_TRANSPORT", httpx.MockTransport(idp.handler))
    monkeypatch.setattr(oidc, "_client", None)
    monkeypatch.setattr(
        app_module, "_OIDC_LIMITER", SlidingWindowRateLimiter(max_events=1000, namespace="t_oidc")
    )
    prev_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'oidc.db'}")
    set_persistence_store(store, clear_cache=True)
    try:
        yield idp
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        store.close()


@pytest_asyncio.fixture
async def client(oidc_env: FakeIdP) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=("203.0.113.9", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as c:
        yield c


async def _start_login(c: httpx.AsyncClient, next_path: str = "/") -> tuple[str, str, dict[str, list[str]]]:
    resp = await c.get("/api/auth/oidc/login", params={"next": next_path})
    assert resp.status_code == 302, resp.text
    location = resp.headers["location"]
    assert location.startswith(f"{ISSUER}/protocol/openid-connect/auth?")
    query = parse_qs(urlsplit(location).query)
    return query["state"][0], query["nonce"][0], query


async def _login(
    c: httpx.AsyncClient,
    idp: FakeIdP,
    *,
    next_path: str = "/",
    code: str = "code-1",
    **claim_overrides: Any,
) -> httpx.Response:
    state, nonce, _ = await _start_login(c, next_path)
    idp.codes[code] = idp.sign(idp.claims(nonce, **claim_overrides))
    return await c.get("/api/auth/oidc/callback", params={"code": code, "state": state})


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_full_login_creates_opaque_session_and_logout_revokes_it(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    assert (await client.get("/api/provers")).status_code == 401
    status = (await client.get("/api/auth/status")).json()
    assert status == {"auth_required": True, "authenticated": False, "oidc_login_url": "/api/auth/oidc/login"}

    start = await client.get("/api/auth/oidc/login", params={"next": "/#sessions"})
    query = parse_qs(urlsplit(start.headers["location"]).query)
    assert query["response_type"] == ["code"]
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT_URI]
    assert query["code_challenge_method"] == ["S256"]
    assert "openid" in query["scope"][0].split()
    bind_cookie = start.headers["set-cookie"].lower()
    assert "httponly" in bind_cookie and "samesite=lax" in bind_cookie and "path=/api/auth/oidc" in bind_cookie

    oidc_env.codes["good"] = oidc_env.sign(oidc_env.claims(query["nonce"][0], groups=["physicists", "vpi-admins"]))
    cb = await client.get("/api/auth/oidc/callback", params={"code": "good", "state": query["state"][0]})
    assert cb.status_code == 302
    assert cb.headers["location"] == "/#sessions"
    cookies = cb.headers.get_list("set-cookie")
    session_cookie = next(c for c in cookies if c.startswith("vpi_session="))
    assert "httponly" in session_cookie.lower() and "samesite=strict" in session_cookie.lower()
    assert "secure" in session_cookie.lower()

    # PKCE: the verifier sent to the token endpoint hashes to the challenge sent to the authorize endpoint.
    sent = oidc_env.token_requests[-1]
    digest = base64.urlsafe_b64encode(hashlib.sha256(sent["code_verifier"].encode()).digest()).rstrip(b"=")
    assert digest.decode() == query["code_challenge"][0]
    assert sent["grant_type"] == "authorization_code" and sent["redirect_uri"] == REDIRECT_URI
    assert oidc_env.token_auth_headers[-1].startswith("Basic ")  # confidential client authenticates

    # The session cookie authenticates API calls; the identity comes from the IdP, namespaced.
    assert (await client.get("/api/provers")).status_code == 200
    status = (await client.get("/api/auth/status")).json()
    assert status["authenticated"] is True
    assert status["user_id"] == "oidc:user-123"
    assert status["role"] == "admin"  # member of VPI_OIDC_ADMIN_GROUPS

    # The cookie value is an opaque random id: it contains neither the user id nor any token.
    raw = client.cookies.get("vpi_session")
    assert raw and "user-123" not in raw and "." not in raw
    assert (await client.post("/api/auth/logout")).status_code == 200
    assert (await client.get("/api/provers")).status_code == 401
    # Replaying the old cookie after logout fails: revocation is server-side and immediate.
    client.cookies.set("vpi_session", raw)
    assert (await client.get("/api/provers")).status_code == 401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_default_role_is_user_and_next_path_is_honoured(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    resp = await _login(client, oidc_env, next_path="/#projects")
    assert resp.status_code == 302 and resp.headers["location"] == "/#projects"
    assert (await client.get("/api/auth/status")).json()["role"] == "user"
    # Non-admin cannot use admin-only endpoints.
    assert (await client.post("/api/projects", json={"title": "t", "core_question": "q"})).status_code == 403


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("evil", ["//evil.example/x", "https://evil.example", "/\\evil.example", "javascript:alert(1)"])
async def test_open_redirect_targets_are_replaced_by_root(
    client: httpx.AsyncClient, oidc_env: FakeIdP, evil: str
) -> None:
    resp = await _login(client, oidc_env, next_path=evil)
    assert resp.status_code == 302 and resp.headers["location"] == "/"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_public_client_without_secret_sends_client_id_and_no_basic_auth(
    client: httpx.AsyncClient, oidc_env: FakeIdP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VPI_OIDC_CLIENT_SECRET")
    resp = await _login(client, oidc_env)
    assert resp.status_code == 302 and resp.headers["location"] == "/"
    assert oidc_env.token_requests[-1]["client_id"] == CLIENT_ID
    assert oidc_env.token_auth_headers[-1] == ""


# ---------------------------------------------------------------------------
# Login-flow attacks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_state_is_single_use(client: httpx.AsyncClient, oidc_env: FakeIdP) -> None:
    state, nonce, _ = await _start_login(client)
    oidc_env.codes["c"] = oidc_env.sign(oidc_env.claims(nonce))
    first = await client.get("/api/auth/oidc/callback", params={"code": "c", "state": state})
    assert first.headers["location"] == "/"
    client.cookies.clear()
    # The binding cookie is gone and the state row is consumed: a replay must fail.
    replay = await client.get("/api/auth/oidc/callback", params={"code": "c", "state": state})
    assert replay.headers["location"] == "/?login_error=failed"
    assert (await client.get("/api/provers")).status_code == 401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_callback_without_matching_browser_binding_is_rejected(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    """Login CSRF / session fixation: a state started in another browser cannot be completed here."""
    state, nonce, _ = await _start_login(client)
    client.cookies.clear()  # this browser never held the binding cookie
    oidc_env.codes["c"] = oidc_env.sign(oidc_env.claims(nonce))
    resp = await client.get("/api/auth/oidc/callback", params={"code": "c", "state": state})
    assert resp.headers["location"] == "/?login_error=failed"
    assert oidc_env.token_requests == []  # rejected before the code is ever redeemed
    assert "vpi_session" not in client.cookies


@pytest.mark.asyncio
@pytest.mark.integration
async def test_unknown_state_and_idp_error_are_rejected(client: httpx.AsyncClient, oidc_env: FakeIdP) -> None:
    resp = await client.get("/api/auth/oidc/callback", params={"code": "c", "state": "nope"})
    assert resp.headers["location"] == "/?login_error=failed"
    resp = await client.get("/api/auth/oidc/callback", params={"error": "access_denied"})
    assert resp.headers["location"] == "/?login_error=failed"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_expired_login_state_is_rejected(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    state, nonce, _ = await _start_login(client)
    store = app_module.STORE
    with store.connection() as conn:
        conn.cursor().execute("UPDATE vpi_oidc_login_state SET expires_at = '2000-01-01T00:00:00+00:00'")
    oidc_env.codes["c"] = oidc_env.sign(oidc_env.claims(nonce))
    resp = await client.get("/api/auth/oidc/callback", params={"code": "c", "state": state})
    assert resp.headers["location"] == "/?login_error=failed"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_token_endpoint_rejection_fails_login(client: httpx.AsyncClient, oidc_env: FakeIdP) -> None:
    state, _, _ = await _start_login(client)
    resp = await client.get("/api/auth/oidc/callback", params={"code": "never-issued", "state": state})
    assert resp.headers["location"] == "/?login_error=failed"
    assert "vpi_session" not in client.cookies


# ---------------------------------------------------------------------------
# ID-token validation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    ("label", "overrides"),
    [
        ("wrong issuer", {"iss": "https://evil.example/realms/vpi"}),
        ("wrong audience", {"aud": "someone-else"}),
        ("expired", {"exp": int(time.time()) - 3600}),
        ("wrong nonce", {"nonce": "attacker-chosen"}),
        ("foreign azp", {"azp": "other-client"}),
        ("multi-audience without azp", {"aud": [CLIENT_ID, "other"]}),
        ("no subject", {"sub": None}),
    ],
)
async def test_invalid_id_token_claims_are_rejected(
    client: httpx.AsyncClient, oidc_env: FakeIdP, label: str, overrides: dict[str, Any]
) -> None:
    state, nonce, _ = await _start_login(client)
    claims = {**oidc_env.claims(nonce), **overrides}
    claims = {k: v for k, v in claims.items() if v is not None}
    oidc_env.codes["c"] = oidc_env.sign(claims)
    resp = await client.get("/api/auth/oidc/callback", params={"code": "c", "state": state})
    assert resp.headers["location"] == "/?login_error=failed", label
    assert "vpi_session" not in client.cookies


@pytest.mark.asyncio
@pytest.mark.integration
async def test_token_signed_by_unknown_key_or_with_unsafe_algorithm_is_rejected(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    attacker_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = (
        "forged-key",
        lambda nonce: oidc_env.sign(oidc_env.claims(nonce), key=attacker_key),
    )
    unknown_kid = (
        "unknown-kid",
        lambda nonce: oidc_env.sign(oidc_env.claims(nonce), kid="rotated-away"),
    )
    hmac_confusion = (
        "hs256-with-public-key-as-secret",
        lambda nonce: jwt.encode(oidc_env.claims(nonce), "x" * 64, algorithm="HS256", headers={"kid": KID}),
    )
    none_alg = (
        "alg-none",
        lambda nonce: jwt.encode(oidc_env.claims(nonce), None, algorithm="none"),
    )
    cases: list[tuple[str, Callable[[str], str]]] = [forged, unknown_kid, hmac_confusion, none_alg]
    for label, make in cases:
        state, nonce, _ = await _start_login(client)
        oidc_env.codes["c"] = make(nonce)
        resp = await client.get("/api/auth/oidc/callback", params={"code": "c", "state": state})
        assert resp.headers["location"] == "/?login_error=failed", label
        assert "vpi_session" not in client.cookies, label


# ---------------------------------------------------------------------------
# Claim mapping / authorization policy
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_allowed_groups_policy_denies_outsiders(
    client: httpx.AsyncClient, oidc_env: FakeIdP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_OIDC_ALLOWED_GROUPS", "staff,vpi-admins")
    denied = await _login(client, oidc_env, groups=["interns"])
    assert denied.headers["location"] == "/?login_error=denied"
    assert "vpi_session" not in client.cookies
    allowed = await _login(client, oidc_env, code="code-2", groups=["staff"])
    assert allowed.headers["location"] == "/"
    assert (await client.get("/api/provers")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.integration
async def test_each_oidc_user_only_sees_their_own_sessions(
    client: httpx.AsyncClient, oidc_env: FakeIdP, tmp_path: Path
) -> None:
    await _login(client, oidc_env, sub="alice")
    created = await client.post("/api/sessions", json={"problem": "alice problem", "auto_run": False})
    assert created.status_code == 200
    sid = created.json()["session_id"]
    assert (await client.get(f"/api/sessions/{sid}")).status_code == 200
    assert created.json()["owner_id"] == "oidc:alice"

    await client.post("/api/auth/logout")
    await _login(client, oidc_env, code="code-b", sub="bob")
    assert (await client.get(f"/api/sessions/{sid}")).status_code == 403
    assert [s["session_id"] for s in (await client.get("/api/sessions")).json()["sessions"]] == []


# ---------------------------------------------------------------------------
# Enabling OIDC closes the development bypass; service tokens keep working as Bearer
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_loopback_bypass_is_disabled_when_oidc_is_configured(oidc_env: FakeIdP) -> None:
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as c:
        assert (await c.get("/api/provers")).status_code == 401
        assert (await c.post("/api/sessions", json={"problem": "x"})).status_code == 401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_token_login_is_disabled_but_bearer_service_tokens_still_work(
    client: httpx.AsyncClient, oidc_env: FakeIdP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_API_TOKEN", "service-account-secret")
    assert (await client.post("/api/auth/login", json={"token": "service-account-secret"})).status_code == 403
    assert "vpi_session" not in client.cookies
    ok = await client.get("/api/provers", headers={"Authorization": "Bearer service-account-secret"})
    assert ok.status_code == 200
    bad = await client.get("/api/provers", headers={"Authorization": "Bearer nope"})
    assert bad.status_code == 401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_bad_bearer_does_not_fall_back_to_a_valid_session_cookie(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    await _login(client, oidc_env)
    assert (await client.get("/api/provers")).status_code == 200
    assert (await client.get("/api/provers", headers={"Authorization": "Bearer wrong"})).status_code == 401


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cookie_authenticated_cross_origin_post_is_rejected(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    await _login(client, oidc_env)
    resp = await client.post(
        "/api/sessions",
        json={"problem": "x", "auto_run": False},
        headers={"Origin": "https://evil.example"},
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
@pytest.mark.integration
async def test_cookie_authenticated_post_with_matching_origin_and_port_is_accepted(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    """Behind nginx on a non-standard port the proxy forwards `Host: host:8443`; Origin must match."""
    await _login(client, oidc_env)
    resp = await client.post(
        "/api/sessions",
        json={"problem": "x", "auto_run": False},
        headers={"Origin": "https://vpi.example:8443", "Host": "vpi.example:8443"},
    )
    assert resp.status_code != 403
    mismatched = await client.post(
        "/api/sessions",
        json={"problem": "x", "auto_run": False},
        headers={"Origin": "https://vpi.example:8443", "Host": "vpi.example"},
    )
    assert mismatched.status_code == 403


@pytest.mark.asyncio
@pytest.mark.integration
async def test_oidc_endpoints_404_when_oidc_not_configured(
    oidc_env: FakeIdP, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VPI_OIDC_ISSUER")
    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as c:
        assert (await c.get("/api/auth/oidc/login")).status_code == 404
        assert (await c.get("/api/auth/oidc/callback")).status_code == 404
        assert "oidc_login_url" not in (await c.get("/api/auth/status")).json()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_idp_outage_gives_generic_503_without_details(
    client: httpx.AsyncClient, oidc_env: FakeIdP, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("idp.internal.corp:8443 refused")

    monkeypatch.setattr(oidc, "HTTP_TRANSPORT", httpx.MockTransport(_down))
    resp = await client.get("/api/auth/oidc/login")
    assert resp.status_code == 503
    assert "idp.internal" not in resp.text and "refused" not in resp.text


# ---------------------------------------------------------------------------
# Session lifetime
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.integration
async def test_idle_and_absolute_expiry_end_the_session(
    client: httpx.AsyncClient, oidc_env: FakeIdP
) -> None:
    await _login(client, oidc_env)
    store = app_module.STORE
    assert (await client.get("/api/provers")).status_code == 200

    with store.connection() as conn:
        conn.cursor().execute("UPDATE vpi_auth_sessions SET idle_expires_at = '2000-01-01T00:00:00+00:00'")
    assert (await client.get("/api/provers")).status_code == 401
    with store.connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM vpi_auth_sessions")
        assert cur.fetchone()[0] == 0  # expired rows are deleted on use

    await _login(client, oidc_env, code="code-2")
    with store.connection() as conn:
        conn.cursor().execute("UPDATE vpi_auth_sessions SET absolute_expires_at = '2000-01-01T00:00:00+00:00'")
    assert (await client.get("/api/provers")).status_code == 401


@pytest.mark.integration
def test_database_stores_only_hashes_and_revoke_user_logs_everyone_out(
    oidc_env: FakeIdP,
) -> None:
    store = app_module.STORE
    sessions = AuthSessionStore(store)
    raw, _ = sessions.create_session(Principal(user_id="oidc:u1", role="user"), "oidc")
    raw2, _ = sessions.create_session(Principal(user_id="oidc:u1", role="user"), "oidc")
    with store.connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT session_hash FROM vpi_auth_sessions")
        stored = {r[0] for r in cur.fetchall()}
    assert raw not in stored and raw2 not in stored
    assert all(len(h) == 64 for h in stored)
    assert sessions.lookup(raw) == Principal(user_id="oidc:u1", role="user")
    assert sessions.revoke_user("oidc:u1") == 2
    assert sessions.lookup(raw) is None and sessions.lookup(raw2) is None
    assert sessions.lookup("") is None and sessions.lookup("x" * 1000) is None


@pytest.mark.integration
def test_prune_expired_removes_stale_sessions_and_login_state(oidc_env: FakeIdP) -> None:
    store = app_module.STORE
    sessions = AuthSessionStore(store)
    sessions.create_session(Principal(user_id="oidc:u1"), "oidc")
    sessions.create_login_state(nonce="n", code_verifier="v", binding="b", next_path="/")
    assert sessions.prune_expired() == 0
    with store.connection() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE vpi_auth_sessions SET absolute_expires_at = '2000-01-01T00:00:00+00:00'")
        cur.execute("UPDATE vpi_oidc_login_state SET expires_at = '2000-01-01T00:00:00+00:00'")
    assert sessions.prune_expired() == 2


@pytest.mark.asyncio
@pytest.mark.integration
async def test_half_configured_oidc_refuses_to_start(
    oidc_env: FakeIdP, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail closed: a deployment that turned SSO on but misconfigured it must not start (or fall open)."""
    monkeypatch.delenv("VPI_OIDC_CLIENT_ID")
    with pytest.raises(oidc.OIDCConfigError):
        async with app.router.lifespan_context(app):
            pass


@pytest.mark.asyncio
@pytest.mark.integration
async def test_dev_mode_loopback_exception_applies_only_without_tokens_or_oidc(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The documented local-development exception: nothing configured -> direct loopback is local admin."""
    for name in ("VPI_API_TOKEN", "VPI_API_TOKENS", "VPI_OIDC_ISSUER"):
        monkeypatch.delenv(name, raising=False)
    local = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    remote = httpx.ASGITransport(app=app, client=("203.0.113.9", 5000))
    async with httpx.AsyncClient(transport=local, base_url="http://localhost") as c:
        assert (await c.get("/api/provers")).status_code == 200
        assert (await c.get("/api/auth/status")).json() == {"auth_required": False, "authenticated": True}
        # ...but never through a proxy (forwarding headers present) ...
        assert (await c.get("/api/provers", headers={"X-Forwarded-For": "203.0.113.9"})).status_code == 403
    async with httpx.AsyncClient(transport=remote, base_url="http://vpi.example.com") as c:
        assert (await c.get("/api/provers")).status_code == 403  # ... and never from a remote peer.

    monkeypatch.setenv("VPI_OIDC_ISSUER", ISSUER)  # turning SSO on removes the exception entirely
    async with httpx.AsyncClient(transport=local, base_url="http://localhost") as c:
        assert (await c.get("/api/provers")).status_code == 401
