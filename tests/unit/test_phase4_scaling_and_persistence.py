from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from backend import persistence
from backend.pubsub import PostgresNotifyPubSub
from backend.security import SlidingWindowRateLimiter
from backend.worker import (
    _REDIS_RENEW_LUA,
    DeliberationJob,
    PostgresAdvisoryLock,
    RedisJobQueue,
    RedisSessionLock,
    session_advisory_lock_key,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("filename", "fallback_ddl"),
    [
        ("001_initial_schema.sql", persistence._FALLBACK_INITIAL_DDL),
        ("002_indexes.sql", persistence._FALLBACK_INDEXES_DDL),
        ("003_budget_usage_columns.sql", persistence._FALLBACK_USAGE_DDL),
        ("004_session_owner_id.sql", persistence._FALLBACK_OWNER_DDL),
        ("005_researcher_roster.sql", persistence._FALLBACK_ROSTER_DDL),
        ("006_researcher_roles.sql", persistence._FALLBACK_ROLES_DDL),
        ("007_projects.sql", persistence._FALLBACK_PROJECTS_DDL),
        ("008_auth_sessions.sql", persistence._FALLBACK_AUTH_SESSIONS_DDL),
        ("009_qcd_vacuum_dark_energy.sql", persistence._FALLBACK_QCD_VACUUM_DE_DDL),
    ],
)
def test_fallback_ddl_matches_migration_files(filename: str, fallback_ddl: str) -> None:
    migration_sql = Path("migrations", filename).read_text(encoding="utf-8")
    expected = [" ".join(s.split()) for s in persistence._split_sql_statements(migration_sql)]
    actual = [" ".join(s.split()) for s in persistence._split_sql_statements(fallback_ddl)]
    assert actual == expected


@pytest.mark.unit
def test_redis_session_lock_renew() -> None:
    calls: list[tuple[str, list[str], list[str]]] = []

    class FakeRedis:
        def __init__(self, return_value: int) -> None:
            self.return_value = return_value

        def register_script(self, script: str) -> Any:
            async def _run(*, keys: list[str], args: list[str]) -> int:
                calls.append((script, keys, args))
                return self.return_value

            return _run

    async def _run() -> None:
        lock_ok = RedisSessionLock(client=FakeRedis(1))
        assert await lock_ok.renew("sess-1", "owner-a", ttl_seconds=45.0) is True
        assert calls[-1] == (_REDIS_RENEW_LUA, ["vpi:lock:sess-1"], ["owner-a", "45"])

        lock_miss = RedisSessionLock(client=FakeRedis(0))
        assert await lock_miss.renew("sess-1", "owner-b", ttl_seconds=45.0) is False

    asyncio.run(_run())


@pytest.mark.unit
def test_postgres_advisory_lock_is_locked_sql_params(monkeypatch: pytest.MonkeyPatch) -> None:
    executed: list[tuple[str, tuple[Any, ...]]] = []

    class FakeCursor:
        async def fetchone(self) -> tuple[bool]:
            return (True,)

    class FakeConn:
        async def __aenter__(self) -> FakeConn:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def execute(self, sql: str, params: tuple[Any, ...]) -> FakeCursor:
            executed.append((sql, params))
            return FakeCursor()

    class FakeAsyncConnection:
        @staticmethod
        async def connect(dsn: str, autocommit: bool = True) -> FakeConn:
            return FakeConn()

    monkeypatch.setitem(
        sys.modules,
        "psycopg",
        SimpleNamespace(AsyncConnection=FakeAsyncConnection),
    )

    async def _run() -> None:
        lock = PostgresAdvisoryLock("postgresql://unused")
        assert await lock.is_locked("sess-xyz") is True

    asyncio.run(_run())

    assert len(executed) == 1
    sql, params = executed[0]
    assert "objsubid = 1" in sql
    assert "classid = %s::oid" in sql
    assert "objid = %s::oid" in sql
    assert "granted = true" in sql
    assert "current_database()" in sql
    key = session_advisory_lock_key("sess-xyz")
    assert params == (str((key >> 32) & 0xFFFFFFFF), str(key & 0xFFFFFFFF))


@pytest.mark.unit
def test_redis_job_queue_blmove_ack_and_requeue() -> None:
    class FakeRedis:
        def __init__(self) -> None:
            self.lists: dict[str, list[str]] = {}
            self.sets: dict[str, set[str]] = {}

        async def sadd(self, key: str, value: str) -> int:
            s = self.sets.setdefault(key, set())
            if value in s:
                return 0
            s.add(value)
            return 1

        async def srem(self, key: str, value: str) -> int:
            s = self.sets.get(key)
            if s and value in s:
                s.remove(value)
                return 1
            return 0

        async def rpush(self, key: str, value: str) -> int:
            self.lists.setdefault(key, []).append(value)
            return len(self.lists[key])

        async def blmove(
            self,
            first_list: str,
            second_list: str,
            timeout: int = 0,
            src: str = "LEFT",
            dest: str = "RIGHT",
        ) -> str | None:
            return await self.lmove(first_list, second_list, src=src, dest=dest)

        async def lmove(
            self,
            first_list: str,
            second_list: str,
            src: str = "LEFT",
            dest: str = "RIGHT",
        ) -> str | None:
            q = self.lists.get(first_list, [])
            if not q:
                return None
            item = q.pop(0) if src == "LEFT" else q.pop()
            dst = self.lists.setdefault(second_list, [])
            if dest == "RIGHT":
                dst.append(item)
            else:
                dst.insert(0, item)
            return item

        async def lrem(self, key: str, count: int, value: str) -> int:
            q = self.lists.get(key, [])
            if value in q:
                q.remove(value)
                return 1
            return 0

    async def _run() -> None:
        client = FakeRedis()
        queue = RedisJobQueue(client=client)
        job = DeliberationJob.create("sess-queue")
        await queue.enqueue(job)
        assert len(client.lists[queue.QUEUE_KEY]) == 1

        dequeued = await queue.dequeue(timeout_seconds=1.0)
        assert dequeued == job
        assert client.lists[queue.QUEUE_KEY] == []
        assert client.lists[queue.PROCESSING_KEY] == [job.to_json()]

        requeued = await queue.requeue_inflight()
        assert requeued == 1
        assert client.lists[queue.QUEUE_KEY] == [job.to_json()]
        assert client.lists[queue.PROCESSING_KEY] == []

        dequeued_again = await queue.dequeue(timeout_seconds=1.0)
        assert dequeued_again == job
        await queue.ack(job)
        assert client.lists[queue.PROCESSING_KEY] == []

    asyncio.run(_run())


@pytest.mark.unit
def test_sliding_window_rate_limiter_check_async() -> None:
    class AllowOnceBackend:
        def __init__(self) -> None:
            self.calls = 0

        def check_and_record(
            self,
            namespace: str,
            key: str,
            now: float,
            window_seconds: float,
            max_events: int,
        ) -> bool:
            self.calls += 1
            return self.calls == 1

    class FailingBackend:
        def check_and_record(
            self,
            namespace: str,
            key: str,
            now: float,
            window_seconds: float,
            max_events: int,
        ) -> bool:
            raise RuntimeError("redis down")

    async def _run() -> None:
        limiter = SlidingWindowRateLimiter(max_events=1, window_seconds=60.0, backend=AllowOnceBackend())
        await limiter.check_async("1.2.3.4")
        with pytest.raises(HTTPException) as exc_info:
            await limiter.check_async("1.2.3.4")
        assert exc_info.value.status_code == 429

        # Falls back to local sliding window when distributed backend raises
        fallback_limiter = SlidingWindowRateLimiter(
            max_events=1, window_seconds=60.0, backend=FailingBackend()
        )
        await fallback_limiter.check_async("5.6.7.8")
        with pytest.raises(HTTPException) as exc_info2:
            await fallback_limiter.check_async("5.6.7.8")
        assert exc_info2.value.status_code == 429

    asyncio.run(_run())


@pytest.mark.unit
def test_postgres_notify_pubsub_on_publish_done(caplog: pytest.LogCaptureFixture) -> None:
    async def _run() -> None:
        pubsub = PostgresNotifyPubSub("postgresql://unused")

        async def _fail(_sid: str, _ev: Any) -> None:
            raise RuntimeError("notify boom")

        pubsub.publish = _fail  # type: ignore[method-assign]
        with caplog.at_level(logging.WARNING, logger="backend.pubsub"):
            pubsub.publish_sync("sess-1", object())  # type: ignore[arg-type]
            if pubsub._pub_queue is not None:
                await pubsub._pub_queue.join()
            await pubsub.close()

        assert any("PostgreSQL publish failed" in rec.message for rec in caplog.records)

    asyncio.run(_run())


@pytest.mark.unit
def test_sqlite_files_are_owner_only_and_new_directory_is_private(tmp_path: Path) -> None:
    db = tmp_path / "fresh" / "vpi.db"
    store = persistence.PersistenceStore(f"sqlite:///{db}")
    try:
        store.ping()
        assert (db.stat().st_mode & 0o777) == 0o600
        assert (db.parent.stat().st_mode & 0o777) == 0o700
        for suffix in ("-wal", "-shm"):
            side = db.with_name(db.name + suffix)
            if side.exists():
                assert (side.stat().st_mode & 0o077) == 0
    finally:
        store.close()


@pytest.mark.unit
def test_existing_world_readable_sqlite_file_is_tightened(tmp_path: Path) -> None:
    db = tmp_path / "old.db"
    db.touch()
    db.chmod(0o644)
    store = persistence.PersistenceStore(f"sqlite:///{db}")
    try:
        assert (db.stat().st_mode & 0o777) == 0o600
    finally:
        store.close()
