"""Opaque server-side login sessions and short-lived OIDC login transactions.

The browser only ever holds a random, unguessable session identifier (`vpi_session` cookie). Everything
else (who the user is, their role, expiry) lives server-side, so a session can be revoked instantly and no
long-lived credential is stored in the browser. Only the SHA-256 hash of each secret is persisted: a
database leak therefore cannot be replayed as a live session or login transaction. SHA-256 (not a slow
KDF) is appropriate because the secrets are 256-bit random values, not human-chosen passwords.

Configuration (environment variables):
  VPI_AUTH_SESSION_MAX_HOURS     Absolute session lifetime (default 8).
  VPI_AUTH_SESSION_IDLE_MINUTES  Sliding idle timeout, capped by the absolute lifetime (default 120).
"""

from __future__ import annotations

import hashlib
import logging
import math
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from .core.env import get_env
from .persistence import PersistenceStore
from .security import Principal

logger = logging.getLogger(__name__)

DEFAULT_MAX_HOURS = 8.0
DEFAULT_IDLE_MINUTES = 120.0
LOGIN_STATE_TTL = timedelta(minutes=10)
_TOUCH_INTERVAL = timedelta(seconds=60)
_MAX_SECRET_LENGTH = 256


def hash_secret(raw: str) -> str:
    """Return the hex SHA-256 of a browser-held random secret (what the database stores)."""
    return hashlib.sha256(raw.encode()).hexdigest()


def _float_env(name: str, default: float) -> float:
    raw = get_env(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Invalid %s; using default %s", name, default)
        return default
    return value if math.isfinite(value) and value > 0 else default


def session_max_age() -> timedelta:
    """Absolute lifetime of a login session (`VPI_AUTH_SESSION_MAX_HOURS`)."""
    return timedelta(hours=_float_env("VPI_AUTH_SESSION_MAX_HOURS", DEFAULT_MAX_HOURS))


def session_idle_timeout() -> timedelta:
    """Sliding inactivity timeout (`VPI_AUTH_SESSION_IDLE_MINUTES`)."""
    return timedelta(minutes=_float_env("VPI_AUTH_SESSION_IDLE_MINUTES", DEFAULT_IDLE_MINUTES))


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class LoginState:
    """A consumed OIDC login transaction (PKCE verifier, nonce and post-login destination)."""

    nonce: str
    code_verifier: str
    binding_hash: str
    next_path: str


class AuthSessionStore:
    """Thin DB layer for opaque sessions and OIDC login state; stateless, so cheap to construct."""

    def __init__(self, store: PersistenceStore) -> None:
        self._store = store

    # ------------------------------------------------------------------ sessions

    def create_session(
        self, principal: Principal, auth_method: Literal["oidc", "token"]
    ) -> tuple[str, datetime]:
        """Create a session; return the raw identifier (give to the browser once) and its expiry."""
        raw = secrets.token_urlsafe(32)
        now = _now()
        absolute = now + session_max_age()
        idle = min(now + session_idle_timeout(), absolute)
        sql = self._store.adapt_sql(
            """
            INSERT INTO vpi_auth_sessions (
                session_hash, user_id, role, auth_method, created_at, last_seen_at,
                idle_expires_at, absolute_expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """
        )
        with self._store.connection() as conn:
            conn.cursor().execute(
                sql,
                (
                    hash_secret(raw),
                    principal.user_id,
                    principal.role,
                    auth_method,
                    now.isoformat(),
                    now.isoformat(),
                    idle.isoformat(),
                    absolute.isoformat(),
                ),
            )
        return raw, absolute

    def lookup(self, raw: str) -> Principal | None:
        """Resolve a presented session identifier to a `Principal`, enforcing both expiry clocks."""
        if not raw or len(raw) > _MAX_SECRET_LENGTH:
            return None
        digest = hash_secret(raw)
        select_sql = self._store.adapt_sql(
            "SELECT user_id, role, last_seen_at, idle_expires_at, absolute_expires_at "
            "FROM vpi_auth_sessions WHERE session_hash = ?"
        )
        with self._store.connection() as conn:
            cur = conn.cursor()
            cur.execute(select_sql, (digest,))
            row = cur.fetchone()
            if row is None:
                return None
            user_id, role, last_seen_raw, idle_raw, absolute_raw = (str(c) for c in row)
            now = _now()
            try:
                last_seen = datetime.fromisoformat(last_seen_raw)
                idle_expires = datetime.fromisoformat(idle_raw)
                absolute_expires = datetime.fromisoformat(absolute_raw)
            except ValueError:
                logger.error("Corrupt auth session row; discarding")
                cur.execute(self._store.adapt_sql("DELETE FROM vpi_auth_sessions WHERE session_hash = ?"), (digest,))
                return None
            if now >= absolute_expires or now >= idle_expires:
                cur.execute(self._store.adapt_sql("DELETE FROM vpi_auth_sessions WHERE session_hash = ?"), (digest,))
                return None
            if now - last_seen >= _TOUCH_INTERVAL:
                new_idle = min(now + session_idle_timeout(), absolute_expires)
                cur.execute(
                    self._store.adapt_sql(
                        "UPDATE vpi_auth_sessions SET last_seen_at = ?, idle_expires_at = ? "
                        "WHERE session_hash = ?"
                    ),
                    (now.isoformat(), new_idle.isoformat(), digest),
                )
        return Principal(user_id=user_id, role="admin" if role == "admin" else "user")

    def revoke(self, raw: str) -> None:
        """Invalidate one session (logout). Unknown identifiers are ignored."""
        if not raw or len(raw) > _MAX_SECRET_LENGTH:
            return
        with self._store.connection() as conn:
            conn.cursor().execute(
                self._store.adapt_sql("DELETE FROM vpi_auth_sessions WHERE session_hash = ?"),
                (hash_secret(raw),),
            )

    def revoke_user(self, user_id: str) -> int:
        """Invalidate every session of a user (offboarding / forced logout); returns the count."""
        with self._store.connection() as conn:
            cur = conn.cursor()
            cur.execute(
                self._store.adapt_sql("DELETE FROM vpi_auth_sessions WHERE user_id = ?"), (user_id,)
            )
            return int(cur.rowcount or 0)

    def prune_expired(self) -> int:
        """Delete expired sessions and stale login transactions; returns the number of rows removed."""
        now = _now().isoformat()
        statements: tuple[tuple[str, tuple[str, ...]], ...] = (
            (
                "DELETE FROM vpi_auth_sessions WHERE absolute_expires_at <= ? OR idle_expires_at <= ?",
                (now, now),
            ),
            ("DELETE FROM vpi_oidc_login_state WHERE expires_at <= ?", (now,)),
        )
        removed = 0
        with self._store.connection() as conn:
            cur = conn.cursor()
            for sql, params in statements:
                cur.execute(self._store.adapt_sql(sql), params)
                removed += int(cur.rowcount or 0)
        return removed

    # ------------------------------------------------------------- login state

    def create_login_state(self, *, nonce: str, code_verifier: str, binding: str, next_path: str) -> str:
        """Persist an OIDC login transaction; return the raw `state` to send to the IdP."""
        state = secrets.token_urlsafe(32)
        sql = self._store.adapt_sql(
            """
            INSERT INTO vpi_oidc_login_state (
                state_hash, nonce, code_verifier, binding_hash, next_path, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """
        )
        with self._store.connection() as conn:
            conn.cursor().execute(
                sql,
                (
                    hash_secret(state),
                    nonce,
                    code_verifier,
                    hash_secret(binding),
                    next_path,
                    (_now() + LOGIN_STATE_TTL).isoformat(),
                ),
            )
        return state

    def consume_login_state(self, state: str) -> LoginState | None:
        """Atomically fetch and delete a login transaction (single use); `None` if unknown or expired."""
        if not state or len(state) > _MAX_SECRET_LENGTH:
            return None
        sql = self._store.adapt_sql(
            "DELETE FROM vpi_oidc_login_state WHERE state_hash = ? "
            "RETURNING nonce, code_verifier, binding_hash, next_path, expires_at"
        )
        with self._store.connection() as conn:
            cur = conn.cursor()
            cur.execute(sql, (hash_secret(state),))
            row = cur.fetchone()
        if row is None:
            return None
        nonce, verifier, binding_hash, next_path, expires_raw = (str(c) for c in row)
        try:
            expired = _now() >= datetime.fromisoformat(expires_raw)
        except ValueError:
            return None
        if expired:
            return None
        return LoginState(nonce=nonce, code_verifier=verifier, binding_hash=binding_hash, next_path=next_path)
