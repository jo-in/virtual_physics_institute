"""OpenID Connect login (Authorization Code flow with PKCE) for browser users.

This module only talks to the identity provider (IdP) and validates what it returns; creating the
application session is `backend.auth_sessions`' job and the HTTP wiring lives in `backend.app`.

Security properties:
  * Authorization Code flow with PKCE (S256), a per-login `state` and `nonce`; all single-use.
  * ID tokens are verified (signature via the IdP's JWKS, `iss`, `aud`, `azp`, `exp`, `iat`, `nonce`) with
    PyJWT. Only asymmetric algorithms are accepted; `none` and HMAC algorithms are never allowed.
  * Issuer, token, JWKS and redirect URLs must be https (plain http is accepted only for loopback hosts,
    so a local development IdP works).
  * Errors surfaced to callers are generic; details go to the server log only.

Configuration (environment variables; setting `VPI_OIDC_ISSUER` turns OIDC on and then the rest is
validated at startup, so a half-configured deployment refuses to start instead of falling open):
  VPI_OIDC_ISSUER          Issuer URL (discovery is read from `<issuer>/.well-known/openid-configuration`).
  VPI_OIDC_CLIENT_ID       Client identifier registered at the IdP.
  VPI_OIDC_CLIENT_SECRET   Client secret (confidential client). Omit for a public PKCE-only client.
  VPI_OIDC_REDIRECT_URI    Exact callback URL registered at the IdP, ending in `/api/auth/oidc/callback`.
  VPI_OIDC_SCOPES          Space/comma separated scopes (default `openid profile email`).
  VPI_OIDC_USER_ID_CLAIM   Claim used as the user id (default `sub`); stored as `oidc:<value>`.
  VPI_OIDC_GROUPS_CLAIM    Claim holding group names (default `groups`; dotted paths such as
                           `realm_access.roles` are supported). It must be present in the ID token.
  VPI_OIDC_ADMIN_GROUPS    Comma separated groups that map to the `admin` role (default: none).
  VPI_OIDC_ALLOWED_GROUPS  Optional comma separated groups; when set, users in none of them are denied.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import quote_plus, urlencode, urlsplit

import httpx
import jwt

from .security import Principal, oidc_enabled

logger = logging.getLogger(__name__)

CALLBACK_PATH = "/api/auth/oidc/callback"
USER_ID_PREFIX = "oidc:"
ALLOWED_ID_TOKEN_ALGORITHMS = frozenset({"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384"})
_HTTP_TIMEOUT_SECONDS = 10.0
_METADATA_TTL_SECONDS = 3600.0
_JWKS_REFRESH_MIN_INTERVAL_SECONDS = 60.0
_CLOCK_SKEW_LEEWAY_SECONDS = 60
_MAX_USER_ID_LENGTH = 128
_MAX_NEXT_PATH_LENGTH = 512
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")

# Test seam: tests install an `httpx.MockTransport` here to emulate an IdP without a network.
HTTP_TRANSPORT: httpx.AsyncBaseTransport | None = None


class OIDCConfigError(RuntimeError):
    """The OIDC environment configuration is incomplete or unsafe (raised at startup)."""


class OIDCError(Exception):
    """A login attempt failed (bad state/code/token). Never shown verbatim to the user."""


class OIDCAccessDeniedError(OIDCError):
    """The IdP authenticated the user, but this application's group policy denies access."""


@dataclass(frozen=True)
class OIDCConfig:
    issuer: str
    client_id: str
    redirect_uri: str
    client_secret: str = field(default="", repr=False)
    scopes: tuple[str, ...] = ("openid", "profile", "email")
    user_id_claim: str = "sub"
    groups_claim: str = "groups"
    admin_groups: frozenset[str] = frozenset()
    allowed_groups: frozenset[str] = frozenset()


def oidc_is_configured() -> bool:
    """True when `VPI_OIDC_ISSUER` is set (the switch that enables OIDC and disables the dev bypass)."""
    return oidc_enabled()


def _is_loopback(host: str) -> bool:
    return host in {"localhost", "127.0.0.1", "::1", "[::1]"}


def _require_secure_url(url: str, what: str) -> None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host or parts.username or parts.password or parts.fragment:
        raise OIDCConfigError(f"{what} must be an absolute URL without credentials or fragment")
    if parts.scheme == "https" or (parts.scheme == "http" and _is_loopback(host)):
        return
    raise OIDCConfigError(f"{what} must use https (http is allowed only for localhost)")


def _csv(name: str) -> frozenset[str]:
    return frozenset(p.strip() for p in os.environ.get(name, "").split(",") if p.strip())


def load_oidc_config() -> OIDCConfig:
    """Read and validate the OIDC settings; raises `OIDCConfigError` when unusable."""
    issuer = os.environ.get("VPI_OIDC_ISSUER", "").strip().rstrip("/")
    client_id = os.environ.get("VPI_OIDC_CLIENT_ID", "").strip()
    redirect_uri = os.environ.get("VPI_OIDC_REDIRECT_URI", "").strip()
    if not issuer:
        raise OIDCConfigError("VPI_OIDC_ISSUER is not set")
    if not client_id or not redirect_uri:
        raise OIDCConfigError("VPI_OIDC_CLIENT_ID and VPI_OIDC_REDIRECT_URI are required with VPI_OIDC_ISSUER")
    _require_secure_url(issuer, "VPI_OIDC_ISSUER")
    _require_secure_url(redirect_uri, "VPI_OIDC_REDIRECT_URI")
    if urlsplit(redirect_uri).path != CALLBACK_PATH or urlsplit(redirect_uri).query:
        raise OIDCConfigError(f"VPI_OIDC_REDIRECT_URI must end with {CALLBACK_PATH} and have no query string")
    scopes = tuple(s for s in re.split(r"[,\s]+", os.environ.get("VPI_OIDC_SCOPES", "").strip()) if s)
    scopes = scopes or ("openid", "profile", "email")
    if "openid" not in scopes:
        scopes = ("openid", *scopes)
    return OIDCConfig(
        issuer=issuer,
        client_id=client_id,
        client_secret=os.environ.get("VPI_OIDC_CLIENT_SECRET", ""),
        redirect_uri=redirect_uri,
        scopes=scopes,
        user_id_claim=os.environ.get("VPI_OIDC_USER_ID_CLAIM", "").strip() or "sub",
        groups_claim=os.environ.get("VPI_OIDC_GROUPS_CLAIM", "").strip() or "groups",
        admin_groups=_csv("VPI_OIDC_ADMIN_GROUPS"),
        allowed_groups=_csv("VPI_OIDC_ALLOWED_GROUPS"),
    )


def validate_oidc_settings() -> None:
    """Startup check: when OIDC is switched on, its configuration must be complete and safe."""
    if oidc_is_configured():
        load_oidc_config()


# ---------------------------------------------------------------------------
# Small pure helpers
# ---------------------------------------------------------------------------


def new_pkce_pair() -> tuple[str, str]:
    """Return a PKCE `(code_verifier, S256 code_challenge)` pair."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def safe_next_path(raw: str | None) -> str:
    """Allow only same-site absolute paths as post-login destinations (no open redirect)."""
    if not raw or len(raw) > _MAX_NEXT_PATH_LENGTH or not raw.startswith("/") or raw.startswith("//"):
        return "/"
    if "\\" in raw or _CONTROL_CHARS.search(raw):
        return "/"
    parts = urlsplit(raw)
    if parts.scheme or parts.netloc:
        return "/"
    return raw


def _claim_value(claims: dict[str, Any], path: str) -> Any:
    """Look a claim up by exact name first (URL-style names contain dots), then by dotted path."""
    if path in claims:
        return claims[path]
    node: Any = claims
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _as_group_set(value: Any) -> frozenset[str]:
    if isinstance(value, str):
        return frozenset({value}) if value else frozenset()
    if isinstance(value, list):
        return frozenset(v for v in value if isinstance(v, str) and v)
    return frozenset()


def principal_from_claims(config: OIDCConfig, claims: dict[str, Any]) -> Principal:
    """Map validated ID-token claims to an application `Principal` (role from group membership)."""
    raw_id = _claim_value(claims, config.user_id_claim)
    if (
        not isinstance(raw_id, str)
        or not raw_id.strip()
        or len(raw_id) > _MAX_USER_ID_LENGTH
        or _CONTROL_CHARS.search(raw_id)
    ):
        raise OIDCError(f"ID token has no usable '{config.user_id_claim}' claim")
    groups = _as_group_set(_claim_value(claims, config.groups_claim))
    if config.allowed_groups and not (groups & config.allowed_groups):
        raise OIDCAccessDeniedError("user is not in any allowed group")
    role: Literal["user", "admin"] = "admin" if groups & config.admin_groups else "user"
    return Principal(user_id=f"{USER_ID_PREFIX}{raw_id.strip()}", role=role)


# ---------------------------------------------------------------------------
# IdP client
# ---------------------------------------------------------------------------


class OIDCClient:
    """Discovery, authorization-URL construction, code exchange and ID-token validation."""

    def __init__(self, config: OIDCConfig) -> None:
        self.config = config
        self._metadata: dict[str, Any] | None = None
        self._metadata_at = 0.0
        self._jwks: list[dict[str, Any]] = []
        self._jwks_at = 0.0

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=_HTTP_TIMEOUT_SECONDS, follow_redirects=False, transport=HTTP_TRANSPORT)

    async def _discovery(self) -> dict[str, Any]:
        if self._metadata is not None and time.monotonic() - self._metadata_at < _METADATA_TTL_SECONDS:
            return self._metadata
        url = f"{self.config.issuer}/.well-known/openid-configuration"
        async with self._http() as http:
            resp = await http.get(url)
        resp.raise_for_status()
        meta = resp.json()
        if not isinstance(meta, dict) or str(meta.get("issuer", "")).rstrip("/") != self.config.issuer:
            raise OIDCError("discovery document issuer does not match VPI_OIDC_ISSUER")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            value = meta.get(key)
            if not isinstance(value, str):
                raise OIDCError(f"discovery document lacks {key}")
            try:
                _require_secure_url(value, key)
            except OIDCConfigError as exc:
                raise OIDCError(str(exc)) from exc
        methods = meta.get("code_challenge_methods_supported")
        if isinstance(methods, list) and "S256" not in methods:
            raise OIDCError("IdP does not support PKCE S256")
        self._metadata, self._metadata_at = meta, time.monotonic()
        return meta

    async def _load_jwks(self, *, force: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        fresh = now - self._jwks_at < _METADATA_TTL_SECONDS
        if self._jwks and fresh and not force:
            return self._jwks
        if force and self._jwks and now - self._jwks_at < _JWKS_REFRESH_MIN_INTERVAL_SECONDS:
            return self._jwks
        meta = await self._discovery()
        async with self._http() as http:
            resp = await http.get(str(meta["jwks_uri"]))
        resp.raise_for_status()
        doc = resp.json()
        if not isinstance(doc, dict):
            raise OIDCError("JWKS document is not a JSON object")
        keys = doc.get("keys")
        if not isinstance(keys, list):
            raise OIDCError("JWKS document has no keys")
        self._jwks = [k for k in keys if isinstance(k, dict)]
        self._jwks_at = now
        return self._jwks

    async def _signing_key(self, kid: str | None, alg: str | None = None) -> Any:
        for force in (False, True):
            keys = await self._load_jwks(force=force)
            sig_keys = [
                jwk
                for jwk in keys
                if jwk.get("use") in (None, "sig")
                and (alg is None or jwk.get("alg") is None or jwk.get("alg") == alg)
            ]
            for jwk in sig_keys:
                if (kid is None and len(sig_keys) == 1) or (kid is not None and jwk.get("kid") == kid):
                    return jwt.PyJWK.from_dict(jwk).key
        raise OIDCError("no matching signing key in the IdP JWKS")

    async def build_authorization_url(self, *, state: str, nonce: str, code_challenge: str) -> str:
        meta = await self._discovery()
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self.config.client_id,
                "redirect_uri": self.config.redirect_uri,
                "scope": " ".join(self.config.scopes),
                "state": state,
                "nonce": nonce,
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
            }
        )
        endpoint = str(meta["authorization_endpoint"])
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"

    async def exchange_code(self, code: str, code_verifier: str) -> str:
        """Redeem the authorization code; return the raw ID token."""
        meta = await self._discovery()
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.config.redirect_uri,
            "code_verifier": code_verifier,
        }
        auth: httpx.BasicAuth | None = None
        if self.config.client_secret:
            supported = meta.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
            if "client_secret_basic" in supported or "client_secret_post" not in supported:
                auth = httpx.BasicAuth(quote_plus(self.config.client_id), quote_plus(self.config.client_secret))
            else:
                data["client_id"] = self.config.client_id
                data["client_secret"] = self.config.client_secret
        else:
            data["client_id"] = self.config.client_id
        async with self._http() as http:
            resp = await http.post(str(meta["token_endpoint"]), data=data, auth=auth or httpx.USE_CLIENT_DEFAULT)
        if resp.status_code != 200:
            logger.warning("OIDC token endpoint rejected the code exchange", extra={"status": resp.status_code})
            raise OIDCError("token endpoint rejected the authorization code")
        payload = resp.json()
        if not isinstance(payload, dict):
            raise OIDCError("token response is not a JSON object")
        id_token = payload.get("id_token")
        if not isinstance(id_token, str) or not id_token:
            raise OIDCError("token response has no id_token")
        return id_token

    async def validate_id_token(self, id_token: str, expected_nonce: str) -> dict[str, Any]:
        """Verify signature and standard claims; return the claims."""
        try:
            header = jwt.get_unverified_header(id_token)
            alg = header.get("alg")
            if alg not in ALLOWED_ID_TOKEN_ALGORITHMS:
                raise OIDCError("ID token uses a disallowed signing algorithm")
            key = await self._signing_key(header.get("kid"), alg=alg)
            claims = jwt.decode(
                id_token,
                key=key,
                algorithms=[alg],
                audience=self.config.client_id,
                issuer=self.config.issuer,
                leeway=_CLOCK_SKEW_LEEWAY_SECONDS,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise OIDCError(f"ID token validation failed: {type(exc).__name__}") from exc
        token_nonce = claims.get("nonce")
        if not isinstance(token_nonce, str) or not hmac.compare_digest(token_nonce.encode(), expected_nonce.encode()):
            raise OIDCError("ID token nonce mismatch")
        audience = claims.get("aud")
        azp = claims.get("azp")
        if (isinstance(audience, list) and len(audience) > 1 and azp != self.config.client_id) or (
            azp is not None and azp != self.config.client_id
        ):
            raise OIDCError("ID token authorized party mismatch")
        return dict(claims)


_client: OIDCClient | None = None


def get_oidc_client() -> OIDCClient:
    """Return the process-wide client (rebuilt when the environment configuration changes)."""
    global _client
    config = load_oidc_config()
    if _client is None or _client.config != config:
        _client = OIDCClient(config)
    return _client
