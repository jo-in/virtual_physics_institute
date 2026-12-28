"""Lightweight SQLite response cache for the VIBE Bio Knowledge Gateway."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from typing import Any


def _cache_key(namespace: str, identifier: str) -> str:
    raw = f"{namespace.strip().lower()}:{identifier.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class BioGatewayCache:
    """Thread-safe SQLite TTL cache (supports ':memory:' for deterministic tests)."""

    def __init__(self, db_path: str = ":memory:", *, default_ttl_seconds: float = 86_400.0) -> None:
        self._default_ttl = max(1.0, float(default_ttl_seconds))
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS vibe_kb_cache (
                    cache_key TEXT PRIMARY KEY,
                    namespace TEXT NOT NULL,
                    identifier TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    expires_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    def get(self, namespace: str, identifier: str) -> dict[str, Any] | None:
        key = _cache_key(namespace, identifier)
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json, expires_at FROM vibe_kb_cache WHERE cache_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            payload_json, expires_at = row
            if float(expires_at) < now:
                self._conn.execute("DELETE FROM vibe_kb_cache WHERE cache_key = ?", (key,))
                self._conn.commit()
                return None
        loaded = json.loads(str(payload_json))
        return loaded if isinstance(loaded, dict) else {"data": loaded}

    def set(
        self,
        namespace: str,
        identifier: str,
        payload: dict[str, Any],
        *,
        ttl_seconds: float | None = None,
    ) -> None:
        key = _cache_key(namespace, identifier)
        ttl = self._default_ttl if ttl_seconds is None else max(1.0, float(ttl_seconds))
        expires_at = time.time() + ttl
        serialized = json.dumps(payload, sort_keys=True)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO vibe_kb_cache (cache_key, namespace, identifier, payload_json, expires_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    expires_at = excluded.expires_at
                """,
                (key, namespace.strip().lower(), identifier.strip(), serialized, expires_at),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
