"""Request-level security helpers: LLM endpoint validation (SSRF), API-token auth, rate limiting.

Configuration (environment variables, never hard-coded):
  VPI_API_TOKEN           Service-account secret accepted as `Authorization: Bearer` on every /api request.
                          Browsers exchange it once for an opaque server-side session (never stored in a cookie).
  VPI_OIDC_ISSUER         Enables OpenID Connect browser login (see `backend.oidc`).
  When neither a token nor OIDC is configured, only direct loopback clients are served (local-development
  exception, see docs/AUTHENTICATION.md); with either configured, loopback gets no special treatment.
  VPI_ALLOWED_LLM_HOSTS   Comma-separated hostnames that may be used as `base_url` even when they are
                          private/loopback (e.g. an internal LLM gateway or a local vLLM server).
  VPI_SESSIONS_PER_MINUTE Max session creations per client per minute (default 10).
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import logging
import socket
import threading
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal, Protocol
from urllib.parse import SplitResult, urlsplit

from fastapi import HTTPException, Request
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .env import get_env

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "vpi_session"
_COOKIE_NAMESPACE = "vpi"
_LOOPBACK_NAMES = {"localhost"}
_INTERNAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")
_LOOPBACK_CLIENTS = {"127.0.0.1", "::1", "localhost"}


def configure_cookie_prefix(prefix: str) -> None:
    """Configure runtime cookie and rate-limit namespace prefix (default ``'vpi'``)."""
    global _COOKIE_NAMESPACE, SESSION_COOKIE_NAME
    clean = (prefix or "vpi").strip().rstrip("_:")
    _COOKIE_NAMESPACE = clean or "vpi"
    SESSION_COOKIE_NAME = f"{_COOKIE_NAMESPACE}_session"


def get_session_cookie_name() -> str:
    """Return the active opaque session cookie name."""
    return SESSION_COOKIE_NAME


class UnsafeEndpointError(ValueError):
    """Raised when an LLM `base_url` could be used for SSRF or credential exfiltration."""


# ---------------------------------------------------------------------------
# LLM endpoint validation (SSRF / credential-exfiltration guard)
# ---------------------------------------------------------------------------


def _allowed_hosts() -> set[str]:
    raw = get_env("ALLOWED_LLM_HOSTS", "")
    return {h.strip().lower().rstrip(".") for h in raw.split(",") if h.strip()}


def configured_ollama_base_url() -> str:
    """Return operator-configured Ollama base URL from `ASC_OLLAMA_BASE_URL` / `VPI_OLLAMA_BASE_URL`, if set."""
    return get_env("OLLAMA_BASE_URL", "").strip().rstrip("/")


def _literal_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def _ip_is_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return (
        ip.is_global
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_unspecified
    )


def _is_loopback_host(host: str) -> bool:
    if host in _LOOPBACK_NAMES:
        return True
    ip = _literal_ip(host)
    return ip is not None and ip.is_loopback


def _effective_port(parts: SplitResult) -> int:
    if parts.port is not None:
        return parts.port
    return 443 if parts.scheme == "https" else 80


def _ollama_loopback_allowed(parts: SplitResult, host: str) -> bool:
    """Gate loopback Ollama endpoints to prevent arbitrary-port loopback SSRF."""
    if not _is_loopback_host(host):
        return False
    pinned = configured_ollama_base_url()
    if pinned:
        try:
            pinned_parts = urlsplit(pinned)
            pinned_host = (pinned_parts.hostname or "").lower().rstrip(".")
            return (
                parts.scheme == pinned_parts.scheme
                and host == pinned_host
                and _effective_port(parts) == _effective_port(pinned_parts)
            )
        except ValueError:
            return False
    if auth_is_configured() or get_env("ENV", "").strip().lower() == "production":
        return False
    # Local unauthenticated development mode: permit only the default Ollama port (11434).
    return _effective_port(parts) == 11434


def validate_llm_base_url(provider: str, base_url: str) -> str:
    """Return the normalised URL or raise `UnsafeEndpointError`.

    Rules (applied without DNS; see `assert_endpoint_resolves_safely` for the resolution check):
      * http(s) only, no userinfo/query/fragment;
      * https required, and host must not be loopback/private/link-local (literal IPs and well-known
        internal names);
      * exceptions: hosts in VPI_ALLOWED_LLM_HOSTS, and `ollama` matching `VPI_OLLAMA_BASE_URL`
        (or port 11434 on loopback in unauthenticated local development mode).
    """
    candidate = (base_url or "").strip()
    if not candidate:
        return ""
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").lower().rstrip(".")
        _ = parts.port  # raises ValueError on a malformed port
    except ValueError as exc:
        raise UnsafeEndpointError("base_url is not a valid URL") from exc

    if parts.scheme not in {"http", "https"} or not host:
        raise UnsafeEndpointError("base_url must be an absolute http(s) URL")
    if parts.username or parts.password:
        raise UnsafeEndpointError("base_url must not embed credentials")
    if parts.query or parts.fragment:
        raise UnsafeEndpointError("base_url must not contain a query string or fragment")

    if host in _allowed_hosts():
        return candidate.rstrip("/")
    if provider == "ollama" and _ollama_loopback_allowed(parts, host):
        return candidate.rstrip("/")

    if parts.scheme != "https":
        raise UnsafeEndpointError("base_url must use https")
    ip = _literal_ip(host)
    if ip is not None:
        if not _ip_is_public(ip):
            raise UnsafeEndpointError("base_url must not point at a private or loopback address")
    elif _is_loopback_host(host) or host.endswith(_INTERNAL_SUFFIXES) or "." not in host:
        raise UnsafeEndpointError("base_url must not point at an internal hostname")
    return candidate.rstrip("/")


def server_key_allowed_for(base_url: str) -> bool:
    """True when a server-held provider key (environment) may be sent to `base_url`.

    Only the vendor's default endpoint (empty `base_url`) and operator-approved hosts
    (`VPI_ALLOWED_LLM_HOSTS`) qualify. Any other client-chosen endpoint must be paired with a
    client-supplied `api_key`; otherwise a caller could point `base_url` at a host they control and
    receive the server's credential.
    """
    if not base_url:
        return True
    host = (urlsplit(base_url).hostname or "").lower().rstrip(".")
    return host in _allowed_hosts()


async def assert_endpoint_resolves_safely(provider: str, base_url: str) -> list[str]:
    """DNS-level check at dispatch time: reject hostnames that resolve to non-public addresses.

    Returns the deduplicated list of validated public IP addresses (or `[]` when `base_url` is
    empty, operator-allowlisted, or a literal IP) so callers can pin TCP dialing to a validated IP.
    """
    if not base_url:
        return []
    parts = urlsplit(base_url)
    host = (parts.hostname or "").lower().rstrip(".")
    if host in _allowed_hosts() or (provider == "ollama" and _ollama_loopback_allowed(parts, host)):
        return []
    if _literal_ip(host) is not None:
        validate_llm_base_url(provider, base_url)
        return []
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeEndpointError("base_url host did not resolve") from exc
    if not infos:
        raise UnsafeEndpointError("base_url host returned no DNS records")
    validated_ips: list[str] = []
    for info in infos:
        raw_ip = str(info[4][0])
        ip = _literal_ip(raw_ip)
        if ip is None or not _ip_is_public(ip):
            raise UnsafeEndpointError("base_url host resolves to a non-public address")
        ip_str = str(ip)
        if ip_str not in validated_ips:
            validated_ips.append(ip_str)
    return validated_ips


# ---------------------------------------------------------------------------
# API authentication + rate limiting
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Principal:
    """Authenticated caller identity attached to `/api` requests."""

    user_id: str
    role: Literal["user", "admin"] = "user"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _configured_token() -> str:
    return get_env("API_TOKEN", "")


def _parse_role(raw_role: object) -> Literal["user", "admin"]:
    return "admin" if str(raw_role).strip().lower() == "admin" else "user"


def _configured_multi_tokens() -> list[tuple[str, Principal]]:
    """Parse `VPI_API_TOKENS` (JSON mapping/list or CSV `user_id:token[:role]`)."""
    raw = get_env("API_TOKENS", "").strip()
    if not raw:
        return []
    entries: list[tuple[str, Principal]] = []
    if raw.startswith(("{", "[")):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON in VPI_API_TOKENS; ignoring multi-token config")
            return []
        if isinstance(parsed, dict):
            for secret, meta in parsed.items():
                tok = str(secret).strip()
                if not tok:
                    continue
                if isinstance(meta, dict):
                    uid = str(meta.get("user_id", "")).strip()
                    role = _parse_role(meta.get("role", "user"))
                else:
                    uid = str(meta).strip()
                    role = "user"
                if uid:
                    entries.append((tok, Principal(user_id=uid, role=role)))
        elif isinstance(parsed, list):
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                tok = str(item.get("token", "")).strip()
                uid = str(item.get("user_id", "")).strip()
                role = _parse_role(item.get("role", "user"))
                if tok and uid:
                    entries.append((tok, Principal(user_id=uid, role=role)))
        return entries

    for part in raw.split(","):
        chunk = part.strip()
        if not chunk:
            continue
        fields = [f.strip() for f in chunk.split(":")]
        if len(fields) not in (2, 3) or not fields[0] or not fields[1]:
            logger.warning("Skipping malformed entry in VPI_API_TOKENS")
            continue
        uid, tok = fields[0], fields[1]
        role = _parse_role(fields[2]) if len(fields) == 3 else "user"
        entries.append((tok, Principal(user_id=uid, role=role)))
    return entries


def validate_api_tokens_settings() -> None:
    """Fail closed at startup if `ASC_API_TOKENS` / `VPI_API_TOKENS` is set but malformed."""
    raw = get_env("API_TOKENS", "").strip()
    if not raw:
        return
    valid_count = 0
    if raw.startswith(("{", "[")):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Invalid JSON in ASC_API_TOKENS/VPI_API_TOKENS: {exc.msg}"
            ) from exc
        if isinstance(parsed, dict):
            for secret, meta in parsed.items():
                tok = str(secret).strip()
                if not tok:
                    raise RuntimeError("Empty token key in ASC_API_TOKENS/VPI_API_TOKENS.")
                if isinstance(meta, dict):
                    uid = str(meta.get("user_id", "")).strip()
                    raw_role = str(meta.get("role", "user")).strip().lower()
                    if raw_role not in ("user", "admin"):
                        raise RuntimeError(
                            f"Invalid role {raw_role!r} in ASC_API_TOKENS/VPI_API_TOKENS (expected 'user' or 'admin')."
                        )
                else:
                    uid = str(meta).strip()
                if not uid:
                    raise RuntimeError("Missing user_id in ASC_API_TOKENS/VPI_API_TOKENS entry.")
                valid_count += 1
        elif isinstance(parsed, list):
            for item in parsed:
                if not isinstance(item, dict):
                    raise RuntimeError("List entries in ASC_API_TOKENS/VPI_API_TOKENS must be JSON objects.")
                tok = str(item.get("token", "")).strip()
                uid = str(item.get("user_id", "")).strip()
                raw_role = str(item.get("role", "user")).strip().lower()
                if not tok or not uid:
                    raise RuntimeError("Each ASC_API_TOKENS/VPI_API_TOKENS entry requires non-empty 'token' and 'user_id'.")
                if raw_role not in ("user", "admin"):
                    raise RuntimeError(
                        f"Invalid role {raw_role!r} in ASC_API_TOKENS/VPI_API_TOKENS (expected 'user' or 'admin')."
                    )
                valid_count += 1
        else:
            raise RuntimeError("ASC_API_TOKENS/VPI_API_TOKENS JSON must be an object or array.")
    else:
        for part in raw.split(","):
            chunk = part.strip()
            if not chunk:
                continue
            fields = [f.strip() for f in chunk.split(":")]
            if len(fields) not in (2, 3) or not fields[0] or not fields[1]:
                raise RuntimeError(
                    "Malformed CSV entry in ASC_API_TOKENS/VPI_API_TOKENS (expected 'user_id:token[:role]')."
                )
            if len(fields) == 3 and fields[2].lower() not in ("user", "admin"):
                raise RuntimeError(
                    f"Invalid role {fields[2]!r} in ASC_API_TOKENS/VPI_API_TOKENS (expected 'user' or 'admin')."
                )
            valid_count += 1
    if valid_count == 0:
        raise RuntimeError("ASC_API_TOKENS/VPI_API_TOKENS is set but defines no valid tokens.")


def oidc_enabled() -> bool:
    """True when `VPI_OIDC_ISSUER` is set; this also switches off the loopback development bypass."""
    return bool(get_env("OIDC_ISSUER", "").strip())


def auth_is_configured() -> bool:
    """Return True if a service token (`VPI_API_TOKEN[S]`) or OIDC login is configured."""
    return bool(_configured_token() or get_env("API_TOKENS", "").strip() or oidc_enabled())


def authenticate_token(candidate: str) -> Principal | None:
    """Constant-time validation against `VPI_API_TOKEN` and `VPI_API_TOKENS`."""
    if not candidate:
        return None
    matched: Principal | None = None
    expected = _configured_token()
    cand_bytes = candidate.encode()
    if expected and hmac.compare_digest(cand_bytes, expected.encode()):
        matched = Principal(user_id="admin", role="admin")
    for secret, principal in _configured_multi_tokens():
        if hmac.compare_digest(cand_bytes, secret.encode()) and matched is None:
            matched = principal
    return matched


def token_matches(candidate: str) -> bool:
    return authenticate_token(candidate) is not None


def assert_session_access(principal: Principal, owner_id: str) -> None:
    """Enforce session ownership (`admin` or matching `owner_id`)."""
    if principal.is_admin or owner_id == principal.user_id:
        return
    raise HTTPException(
        status_code=403,
        detail="Access denied: you do not own this session",
    )


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return ""


SessionLookup = Callable[[str], Awaitable[Principal | None]]
_session_lookup: SessionLookup | None = None


def set_session_lookup(lookup: SessionLookup | None) -> None:
    """Install the resolver for opaque session cookies (wired by `backend.app`; avoids a circular import)."""
    global _session_lookup
    _session_lookup = lookup


async def resolve_session_principal(request: Request) -> Principal | None:
    """Resolve the active session cookie to a `Principal` via the installed lookup, if any."""
    raw = request.cookies.get(get_session_cookie_name(), "")
    if not raw or _session_lookup is None:
        return None
    return await _session_lookup(raw)


def _same_origin_or_absent(request: Request) -> bool:
    """CSRF guard for cookie-authenticated unsafe methods.

    Checks `Sec-Fetch-Site`, then `Origin`, then `Referer` against effective scheme + case-insensitive Host.
    """
    sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch_site == "cross-site":
        return False

    expected_scheme = effective_request_scheme(request)
    expected_host = (request.headers.get("host") or "").strip().lower()

    origin = (request.headers.get("origin") or "").strip()
    if origin:
        parts = urlsplit(origin)
        return (
            parts.scheme.lower() == expected_scheme
            and parts.netloc.lower() == expected_host
        )

    referer = (request.headers.get("referer") or "").strip()
    if referer:
        parts = urlsplit(referer)
        return (
            parts.scheme.lower() == expected_scheme
            and parts.netloc.lower() == expected_host
        )

    return True


def enforce_same_origin_for_cookie_auth(request: Request) -> None:
    """Reject cross-origin unsafe requests that are authenticated only by the session cookie."""
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not _same_origin_or_absent(request):
        raise HTTPException(status_code=403, detail="Cross-origin request rejected")


_PROXY_FORWARDING_HEADERS = (
    "x-forwarded-for",
    "forwarded",
    "x-real-ip",
    "x-forwarded-host",
    "x-forwarded-proto",
    "cf-connecting-ip",
)


async def require_api_access(request: Request) -> Principal:
    """FastAPI dependency protecting every /api route.

    * Token or OIDC configured -> a valid `Authorization: Bearer` service token, or else an opaque
                                  `vpi_session` cookie, yields a `Principal`. Presented bearer
                                  credentials never fall back to the cookie, and failed bearer
                                  attempts are fail-closed rate limited per client IP.
    * Neither configured       -> only direct loopback clients (with no proxy forwarding headers)
                                  are accepted as local admin (fail closed for remote/proxied callers).
                                  This is the documented local-development exception.
    """
    if auth_is_configured():
        bearer = _bearer_token(request)
        if bearer:
            client_ip = extract_client_ip(request)
            await BEARER_AUTH_FAILURE_LIMITER.ensure_not_limited_async(client_ip)
            principal = authenticate_token(bearer)
            if principal is None:
                await BEARER_AUTH_FAILURE_LIMITER.check_async(client_ip)
        else:
            principal = await resolve_session_principal(request)
            if principal is not None:
                enforce_same_origin_for_cookie_auth(request)
        if principal is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        request.state.principal = principal
        return principal

    if any(request.headers.get(h) for h in _PROXY_FORWARDING_HEADERS):
        raise HTTPException(
            status_code=403,
            detail="Proxied access requires VPI_API_TOKEN or OIDC login to be configured",
        )

    client_host = request.client.host if request.client else ""
    if client_host not in _LOOPBACK_CLIENTS:
        raise HTTPException(
            status_code=403,
            detail="Remote access requires VPI_API_TOKEN or OIDC login to be configured",
        )
    local_principal = Principal(user_id="local", role="admin")
    request.state.principal = local_principal
    return local_principal


_REDIS_SLIDING_WINDOW_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local max_events = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
if count >= max_events then
    return 0
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, math.ceil(window * 1000))
return 1
"""


_REDIS_SLIDING_WINDOW_CHECK_LUA = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local max_events = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
if count >= max_events then
    return 0
end
return 1
"""


class RateLimitBackend(Protocol):
    """Pluggable distributed backend for sliding-window rate limiting."""

    def check_and_record(
        self,
        namespace: str,
        key: str,
        now: float,
        window_seconds: float,
        max_events: int,
    ) -> bool: ...


class RedisRateLimitBackend:
    """Atomic Redis Lua sliding-window rate limiter shared across API replicas."""

    def __init__(self, redis_url: str | None = None, client: Any | None = None) -> None:
        self._url = (redis_url or "").strip() or get_env("REDIS_URL", "").strip()
        self._client = client
        self._script: Any | None = None
        self._check_script: Any | None = None
        self._seq = 0
        self._instance_id = uuid.uuid4().hex[:8]
        self._lock = threading.Lock()

    def _get_script(self) -> Any:
        with self._lock:
            if self._client is None:
                import redis

                self._client = redis.Redis.from_url(
                    self._url,
                    socket_connect_timeout=3.0,
                    socket_timeout=5.0,
                )
            if self._script is None:
                self._script = self._client.register_script(_REDIS_SLIDING_WINDOW_LUA)
            return self._script

    def _get_check_script(self) -> Any:
        with self._lock:
            if self._client is None:
                import redis

                self._client = redis.Redis.from_url(
                    self._url,
                    socket_connect_timeout=3.0,
                    socket_timeout=5.0,
                )
            if self._check_script is None:
                self._check_script = self._client.register_script(_REDIS_SLIDING_WINDOW_CHECK_LUA)
            return self._check_script

    def close(self) -> None:
        with self._lock:
            client = self._client
            self._client = None
            self._script = None
            self._check_script = None
        if client is not None and hasattr(client, "close"):
            client.close()

    def is_allowed(
        self,
        namespace: str,
        key: str,
        now: float,
        window_seconds: float,
        max_events: int,
    ) -> bool:
        redis_key = f"{_COOKIE_NAMESPACE}:ratelimit:{namespace}:{key}"
        script = self._get_check_script()
        allowed = script(
            keys=[redis_key],
            args=[now, window_seconds, max_events],
        )
        return bool(int(allowed))

    def check_and_record(
        self,
        namespace: str,
        key: str,
        now: float,
        window_seconds: float,
        max_events: int,
    ) -> bool:
        with self._lock:
            self._seq += 1
            seq = self._seq
        redis_key = f"{_COOKIE_NAMESPACE}:ratelimit:{namespace}:{key}"
        member = f"{now:.6f}:{self._instance_id}:{seq}"
        script = self._get_script()
        allowed = script(
            keys=[redis_key],
            args=[now, window_seconds, max_events, member],
        )
        return bool(int(allowed))


class SlidingWindowRateLimiter:
    """Per-key sliding-window limiter with optional Redis distributed backend.

    When a configured distributed backend fails, a limiter created with `fail_closed=True` answers
    `503` instead of silently counting per process (which would multiply the allowed rate by the
    replica count). `VPI_RATE_LIMIT_FAIL_MODE=closed|open` overrides the per-limiter default.
    Without `VPI_REDIS_URL` there is no distributed backend and local counters are the design.
    """

    def __init__(
        self,
        max_events: int,
        window_seconds: float = 60.0,
        max_keys: int = 10_000,
        prune_every: int = 64,
        *,
        namespace: str = "default",
        backend: RateLimitBackend | None = None,
        fail_closed: bool = False,
    ) -> None:
        self.max_events = max_events
        self.window = window_seconds
        self.max_keys = max(1, max_keys)
        self._prune_every = max(1, prune_every)
        self._checks = 0
        self._events: dict[str, deque[float]] = {}
        self.namespace = namespace
        self._backend = backend
        self._fail_closed = fail_closed
        self._auto_redis_url: str | None = None
        self._auto_redis_backend: RedisRateLimitBackend | None = None

    def set_backend(self, backend: RateLimitBackend | None) -> None:
        """Override the distributed rate-limit backend (e.g. shared Redis or test stub)."""
        self._backend = backend

    def _fails_closed(self) -> bool:
        """`VPI_RATE_LIMIT_FAIL_MODE=closed|open` overrides the per-limiter default."""
        mode = get_env("RATE_LIMIT_FAIL_MODE", "").strip().lower()
        if mode == "closed":
            return True
        if mode == "open":
            return False
        return self._fail_closed

    def _active_backend(self) -> RateLimitBackend | None:
        if self._backend is not None:
            return self._backend
        url = get_env("REDIS_URL", "").strip()
        if not url:
            return None
        if self._auto_redis_backend is None or self._auto_redis_url != url:
            try:
                import redis  # noqa: F401
            except ImportError as exc:
                raise RuntimeError("VPI_REDIS_URL is set but the 'redis' package is not installed") from exc
            self._auto_redis_url = url
            self._auto_redis_backend = RedisRateLimitBackend(redis_url=url)
        return self._auto_redis_backend

    def _prune(self, now: float) -> None:
        expired = [
            k
            for k, bucket in self._events.items()
            if not bucket or now - bucket[-1] > self.window
        ]
        for k in expired:
            del self._events[k]
        if len(self._events) > self.max_keys:
            overflow = len(self._events) - self.max_keys
            oldest = sorted(
                self._events.items(),
                key=lambda item: item[1][-1] if item[1] else 0.0,
            )[:overflow]
            for k, _ in oldest:
                del self._events[k]

    def _check_local(self, key: str) -> None:
        now = time.monotonic()
        self._checks += 1
        if self._checks >= self._prune_every or (
            key not in self._events and len(self._events) >= self.max_keys
        ):
            self._prune(now)
            self._checks = 0

        bucket = self._events.get(key)
        if bucket is None:
            if len(self._events) >= self.max_keys:
                oldest_key = min(
                    self._events,
                    key=lambda k: self._events[k][-1] if self._events[k] else 0.0,
                )
                del self._events[oldest_key]
            bucket = deque()
            self._events[key] = bucket

        while bucket and now - bucket[0] > self.window:
            bucket.popleft()
        if len(bucket) >= self.max_events:
            raise HTTPException(status_code=429, detail="Too many requests; slow down")
        bucket.append(now)

    def _backend_failed(self) -> None:
        """Handle an unusable distributed backend: reject (fail closed) or fall back to local counters."""
        if self._fails_closed():
            logger.error(
                "Distributed rate-limit backend failed; rejecting request (fail closed)",
                extra={"namespace": self.namespace},
                exc_info=True,
            )
            raise HTTPException(status_code=503, detail="Service temporarily unavailable")
        logger.warning(
            "Distributed rate-limit backend failed; falling back to local window",
            extra={"namespace": self.namespace},
            exc_info=True,
        )

    def check(self, key: str) -> None:
        allowed: bool | None = None
        try:
            backend = self._active_backend()
            if backend is not None:
                allowed = backend.check_and_record(
                    self.namespace,
                    key,
                    time.time(),
                    self.window,
                    self.max_events,
                )
        except Exception:  # noqa: BLE001
            self._backend_failed()
        if allowed is None:
            self._check_local(key)
        elif not allowed:
            raise HTTPException(status_code=429, detail="Too many requests; slow down")

    def _check_blocked_local(self, key: str) -> None:
        """Raise 429 if `key` has already reached `max_events` in the current window (does not record)."""
        now = time.monotonic()
        bucket = self._events.get(key)
        if bucket is None:
            return
        while bucket and now - bucket[0] > self.window:
            bucket.popleft()
        if len(bucket) >= self.max_events:
            raise HTTPException(status_code=429, detail="Too many requests; slow down")

    async def ensure_not_limited_async(self, key: str) -> None:
        """Reject with 429 if `key` is already locked out, without recording a new failure."""
        allowed: bool | None = None
        try:
            backend = self._active_backend()
            is_allowed_fn = getattr(backend, "is_allowed", None) if backend is not None else None
            if callable(is_allowed_fn):
                allowed = bool(
                    await asyncio.to_thread(
                        is_allowed_fn,
                        self.namespace,
                        key,
                        time.time(),
                        self.window,
                        self.max_events,
                    )
                )
        except Exception:  # noqa: BLE001
            self._backend_failed()
        if allowed is None:
            self._check_blocked_local(key)
        elif not allowed:
            raise HTTPException(status_code=429, detail="Too many requests; slow down")

    async def check_async(self, key: str) -> None:
        allowed: bool | None = None
        try:
            backend = self._active_backend()
            if backend is not None:
                allowed = await asyncio.to_thread(
                    backend.check_and_record,
                    self.namespace,
                    key,
                    time.time(),
                    self.window,
                    self.max_events,
                )
        except Exception:  # noqa: BLE001
            self._backend_failed()
        if allowed is None:
            self._check_local(key)
        elif not allowed:
            raise HTTPException(status_code=429, detail="Too many requests; slow down")


def _sessions_per_minute() -> int:
    try:
        return max(1, int(get_env("SESSIONS_PER_MINUTE", "10")))
    except ValueError:
        return 10


SESSION_CREATION_LIMITER = SlidingWindowRateLimiter(
    max_events=_sessions_per_minute(),
    namespace="session_create",
)


def _bearer_auth_failures_per_minute() -> int:
    try:
        return max(1, int(get_env("BEARER_AUTH_FAILURES_PER_MINUTE", "20")))
    except ValueError:
        return 20


BEARER_AUTH_FAILURE_LIMITER = SlidingWindowRateLimiter(
    max_events=_bearer_auth_failures_per_minute(),
    namespace="bearer_auth_fail",
    fail_closed=True,
)


def docs_enabled() -> bool:
    """Return whether Swagger/ReDoc/OpenAPI endpoints should be served."""
    raw = get_env("ENABLE_DOCS", "").strip().lower()
    if raw in {"1", "true", "yes"}:
        return True
    if raw in {"0", "false", "no"}:
        return False
    return get_env("ENV", "").strip().lower() != "production"


def trust_proxy_headers() -> bool:
    """Return True only when X-Forwarded-For / X-Real-IP headers from a trusted proxy may be used."""
    return get_env("TRUST_PROXY_HEADERS", "0").strip().lower() in {"1", "true", "yes"}


def configured_trusted_proxies() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    """Parse optional comma-separated trusted proxy IPs/CIDRs from `VPI_TRUSTED_PROXIES`."""
    raw = get_env("TRUSTED_PROXIES", "").strip()
    if not raw:
        return []
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in raw.split(","):
        token = entry.strip()
        if not token:
            continue
        try:
            nets.append(ipaddress.ip_network(token, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid CIDR/IP in VPI_TRUSTED_PROXIES: %r", token)
    return nets


def is_trusted_proxy_peer(peer_host: str) -> bool:
    """True when `peer_host` is an allowed reverse proxy (CIDR allowlist if set, else VPI_TRUST_PROXY_HEADERS)."""
    if get_env("TRUSTED_PROXIES", "").strip():
        nets = configured_trusted_proxies()
        if not nets:
            return False
        ip = _literal_ip(peer_host)
        if ip is None:
            return False
        mapped = getattr(ip, "ipv4_mapped", None)
        if mapped is not None:
            ip = mapped
        return any(ip in net for net in nets)
    return trust_proxy_headers()


def _header_values(headers: Any, name: str) -> list[str]:
    """Return all header values for `name` (supports Starlette `Headers.getlist` and plain `dict` mocks)."""
    getlist = getattr(headers, "getlist", None)
    if callable(getlist):
        return [str(v) for v in getlist(name)]
    raw = headers.get(name) if hasattr(headers, "get") else None
    return [str(raw)] if raw else []


def effective_request_scheme(request: Request) -> str:
    """Return effective HTTP scheme, honoring `X-Forwarded-Proto` only from trusted proxies."""
    peer = request.client.host if request.client else ""
    if is_trusted_proxy_peer(peer):
        xfp_values = _header_values(request.headers, "x-forwarded-proto")
        for raw_xfp in reversed(xfp_values):
            proto = raw_xfp.rsplit(",", 1)[-1].strip().lower()
            if proto in {"http", "https"}:
                return proto
    return (request.url.scheme or "http").lower()


def effective_scope_scheme(scope: Scope) -> str:
    """Return effective HTTP scheme for a raw ASGI scope, honoring `X-Forwarded-Proto` from trusted proxies."""
    client = scope.get("client")
    peer = str(client[0]) if client and len(client) >= 1 else ""
    if is_trusted_proxy_peer(peer):
        xfp_values: list[str] = []
        for raw_k, raw_v in scope.get("headers") or ():
            if raw_k.lower() == b"x-forwarded-proto":
                xfp_values.append(raw_v.decode("latin-1"))
        if xfp_values:
            proto = xfp_values[-1].rsplit(",", 1)[-1].strip().lower()
            if proto in {"http", "https"}:
                return proto
    return str(scope.get("scheme", "http")).lower()


def extract_client_ip(request: Request) -> str:
    """Resolve client IP for rate limiting, respecting proxy headers only from trusted proxies.

    Uses the RIGHT-most `X-Forwarded-For` entry: that is the address the single trusted reverse proxy
    observed. Left-hand entries are client-supplied and can be rotated freely to evade rate limits.
    """
    peer = request.client.host if request.client else "unknown"
    if is_trusted_proxy_peer(peer):
        for raw_xff in reversed(_header_values(request.headers, "x-forwarded-for")):
            for part in reversed(raw_xff.split(",")):
                candidate = part.strip()
                if candidate:
                    return candidate
        for raw_xri in reversed(_header_values(request.headers, "x-real-ip")):
            candidate = raw_xri.strip()
            if candidate:
                return candidate
    return peer


def cookie_secure_flag(request_scheme: str) -> bool:
    """Return Cookie `Secure` attribute based on VPI_COOKIE_SECURE (`auto|true|false`)."""
    mode = get_env("COOKIE_SECURE", "auto").strip().lower()
    if mode in {"true", "1", "yes"}:
        return True
    if mode in {"false", "0", "no"}:
        return False
    return request_scheme.lower() == "https"


def should_send_hsts(request_scheme: str) -> bool:
    """Emit HSTS when served over HTTPS or when VPI_COOKIE_SECURE=true behind a TLS proxy."""
    return request_scheme.lower() == "https" or (
        get_env("COOKIE_SECURE", "auto").strip().lower() in {"true", "1", "yes"}
    )


async def limit_session_creation(request: Request) -> None:
    await SESSION_CREATION_LIMITER.check_async(extract_client_ip(request))


# ---------------------------------------------------------------------------
# Response security headers
# ---------------------------------------------------------------------------

# The UI is same-origin only: no third-party scripts/fonts/connections and no inline scripts. Inline
# `style` attributes are still used by the UI and by KaTeX, hence `style-src 'unsafe-inline'`.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)
HSTS_HEADER_VALUE = "max-age=31536000; includeSubDomains"
_DOCS_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})
_BASE_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
_CSP_PATH_PREFIXES = ("/static/",)
_API_PATH_PREFIX = "/api/"


class SecurityHeadersMiddleware:
    """Pure ASGI middleware (safe for SSE streams) adding security headers to every HTTP response.

    The CSP is limited to the app's own UI (`/` and `/static/*`); FastAPI's `/docs` pages load Swagger UI
    from a CDN with an inline script and would break under it. Also enforces production docs toggle.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        is_ui = path == "/" or path.startswith(_CSP_PATH_PREFIXES)
        is_api = path.startswith(_API_PATH_PREFIX)
        scheme = effective_scope_scheme(scope)
        send_hsts = should_send_hsts(scheme)

        if path in _DOCS_PATHS and not docs_enabled():
            raw_headers: list[tuple[bytes, bytes]] = [
                (b"content-type", b"application/json"),
                *((k.lower().encode("ascii"), v.encode("ascii")) for k, v in _BASE_SECURITY_HEADERS.items()),
            ]
            if send_hsts:
                raw_headers.append((b"strict-transport-security", HSTS_HEADER_VALUE.encode("ascii")))
            await send({"type": "http.response.start", "status": 404, "headers": raw_headers})
            await send({"type": "http.response.body", "body": b'{"detail":"Not Found"}'})
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in _BASE_SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                if is_ui:
                    headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
                if is_api:
                    # Responses can carry per-user data; keep them out of shared and browser caches.
                    headers.setdefault("Cache-Control", "no-store")
                if send_hsts:
                    headers.setdefault("Strict-Transport-Security", HSTS_HEADER_VALUE)
            await send(message)

        await self.app(scope, receive, send_with_headers)


# ---------------------------------------------------------------------------
# Trusted Host / DNS-rebinding guard for local unauthenticated mode
# ---------------------------------------------------------------------------

_LOCAL_TRUSTED_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def configured_allowed_hosts() -> list[str]:
    """Return operator-configured allowed Host values from `VPI_ALLOWED_HOSTS` (comma-separated)."""
    raw = get_env("ALLOWED_HOSTS", "").strip()
    if not raw:
        return []
    entries: list[str] = []
    for part in raw.split(","):
        item = part.strip().lower().rstrip(".")
        if not item:
            continue
        if item == "*" or item.startswith("*."):
            entries.append(item)
            continue
        literal_ip = _literal_ip(item)
        if literal_ip is not None:
            entries.append(str(literal_ip).lower())
            continue
        parsed = _parse_host_header(item)
        if parsed:
            entries.append(parsed)
    return entries


def _parse_host_header(raw_host: str) -> str | None:
    """Extract normalized lowercase hostname from an HTTP `Host` header, or None if malformed."""
    value = raw_host.strip()
    if not value or any(ch in value for ch in (" ", "\t", "\r", "\n", "/", "@", "\\")):
        return None
    if value.startswith("["):
        end = value.find("]")
        if end == -1:
            return None
        host = value[1:end]
        rest = value[end + 1 :]
        if rest:
            if not rest.startswith(":") or not rest[1:].isdigit():
                return None
        return host.lower()
    if ":" in value:
        host, port = value.rsplit(":", 1)
        if not host or not port.isdigit() or ":" in host:
            return None
        return host.lower().rstrip(".")
    return value.lower().rstrip(".")


def _is_host_allowed(hostname: str, allowed: Iterable[str]) -> bool:
    for entry in allowed:
        if entry == "*":
            return True
        if entry.startswith("*."):
            suffix = entry[1:]
            if hostname.endswith(suffix) and len(hostname) > len(suffix):
                return True
        elif hostname == entry:
            return True
    return False


class TrustedHostGuardMiddleware:
    """Pure ASGI middleware blocking DNS-rebinding Host headers in local mode (or via VPI_ALLOWED_HOSTS)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        scope_type = scope.get("type")
        if scope_type not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        raw_allowed = get_env("ALLOWED_HOSTS", "").strip()
        configured = configured_allowed_hosts()
        if raw_allowed:
            # Fail closed if operator configured VPI_ALLOWED_HOSTS with no parseable entries.
            allowed: Iterable[str] = configured
        elif not auth_is_configured():
            allowed = _LOCAL_TRUSTED_HOSTS
        else:
            await self.app(scope, receive, send)
            return

        host_headers = [
            v.decode("latin-1")
            for k, v in (scope.get("headers") or ())
            if k.lower() == b"host"
        ]
        hostname = _parse_host_header(host_headers[0]) if len(host_headers) == 1 else None
        if hostname is not None and _is_host_allowed(hostname, allowed):
            await self.app(scope, receive, send)
            return

        if (
            scope_type == "http"
            and scope.get("path") in {"/healthz", "/readyz"}
            and scope.get("method", "GET") in {"GET", "HEAD"}
            and hostname is not None
        ):
            ip = _literal_ip(hostname)
            if hostname == "localhost" or (ip is not None and (ip.is_loopback or ip.is_private)):
                await self.app(scope, receive, send)
                return

        if scope_type == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return

        raw_headers = [
            (b"content-type", b"application/json"),
            *((k.lower().encode("ascii"), v.encode("ascii")) for k, v in _BASE_SECURITY_HEADERS.items()),
        ]
        await send({"type": "http.response.start", "status": 400, "headers": raw_headers})
        await send({"type": "http.response.body", "body": b'{"detail":"Invalid host header"}'})


DEFAULT_MAX_REQUEST_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB


def configured_max_request_body_bytes() -> int:
    raw = get_env("MAX_REQUEST_BODY_BYTES", "").strip()
    if not raw:
        return DEFAULT_MAX_REQUEST_BODY_BYTES
    try:
        return max(4096, int(raw))
    except ValueError:
        return DEFAULT_MAX_REQUEST_BODY_BYTES


class _PayloadTooLargeError(StarletteHTTPException):
    """HTTP 413 signal raised by `BodySizeLimitMiddleware` when streamed request body exceeds cap."""

    def __init__(self) -> None:
        super().__init__(status_code=413, detail="Request body too large")


class BodySizeLimitMiddleware:
    """Pure ASGI middleware bounding HTTP request body sizes before FastAPI parses JSON."""

    def __init__(self, app: ASGIApp, *, max_bytes: int | None = None) -> None:
        self.app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        limit = self._max_bytes if self._max_bytes is not None else configured_max_request_body_bytes()
        for k, v in scope.get("headers") or ():
            if k.lower() == b"content-length":
                try:
                    if int(v.decode("latin-1").strip()) > limit:
                        await self._send_413(send)
                        return
                except ValueError:
                    pass

        received = 0
        response_started = False

        async def _limited_receive() -> Message:
            nonlocal received
            msg = await receive()
            if msg["type"] == "http.request":
                body = msg.get("body", b"")
                received += len(body)
                if received > limit:
                    raise _PayloadTooLargeError()
            return msg

        async def _tracking_send(message: Message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, _limited_receive, _tracking_send)
        except _PayloadTooLargeError:
            if not response_started:
                await self._send_413(send)

    @staticmethod
    async def _send_413(send: Send) -> None:
        raw_headers = [
            (b"content-type", b"application/json"),
            *((k.lower().encode("ascii"), v.encode("ascii")) for k, v in _BASE_SECURITY_HEADERS.items()),
        ]
        await send({"type": "http.response.start", "status": 413, "headers": raw_headers})
        await send({"type": "http.response.body", "body": b'{"detail":"Request body too large"}'})
