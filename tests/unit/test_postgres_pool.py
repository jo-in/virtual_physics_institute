"""Unit tests for PostgreSQL ConnectionPool sizing, non-locking checkout, and close."""

from __future__ import annotations

import sys
import types
from contextlib import contextmanager
from typing import Any

import pytest

from backend.persistence import PersistenceStore


@pytest.mark.unit
def test_postgres_pool_config_checkout_non_locking_and_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_pools: list[Any] = []

    class _FakeCursor:
        def execute(self, sql: str, params: Any = None) -> None:
            pass

        def fetchall(self) -> list[tuple[Any, ...]]:
            if created_pools and not created_pools[0].returned_migrations:
                created_pools[0].returned_migrations = True
                return [("001_initial_schema",), ("002_indexes",)]
            return []

        def fetchone(self) -> tuple[int]:
            return (1,)

    class _FakeConn:
        def __init__(self) -> None:
            self.committed = False
            self.rolled_back = False

        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

        def commit(self) -> None:
            self.committed = True

        def rollback(self) -> None:
            self.rolled_back = True

    class _FakeConnectionPool:
        @staticmethod
        def check_connection(conn: Any) -> None:
            pass

        def __init__(
            self,
            *,
            conninfo: str,
            min_size: int,
            max_size: int,
            open: bool,
            check: Any,
        ) -> None:
            self.conninfo = conninfo
            self.min_size = min_size
            self.max_size = max_size
            self.open = open
            self.check = check
            self.closed = False
            self.checkouts = 0
            self.returned_migrations = False
            created_pools.append(self)

        @contextmanager
        def connection(self) -> Any:
            self.checkouts += 1
            yield _FakeConn()

        def close(self) -> None:
            self.closed = True

    fake_mod = types.ModuleType("psycopg_pool")
    fake_mod.ConnectionPool = _FakeConnectionPool  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "psycopg_pool", fake_mod)
    monkeypatch.setenv("VPI_DB_POOL_MIN", "3")
    monkeypatch.setenv("VPI_DB_POOL_MAX", "12")

    store = PersistenceStore("postgresql://vpi:secret@db.example:5432/vpi")
    assert len(created_pools) == 1
    pool = created_pools[0]
    assert pool.min_size == 3
    assert pool.max_size == 12
    assert pool.open is True
    assert pool.check is _FakeConnectionPool.check_connection

    # Holding SQLite's lock must NOT block PostgreSQL pooled operations.
    assert store._lock.acquire(blocking=False)
    try:
        assert store.ping() is True
        assert pool.checkouts >= 2
    finally:
        store._lock.release()

    store.close()
    assert pool.closed is True
    assert store._pg_pool is None
