"""Durable background deliberation worker, job queue backends, and distributed session locks."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import signal
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from agentic_science_sandbox.sandbox import validate_verifier_settings

from .contracts import DomainPlugin
from .env import get_env
from .llm_provider import close_shared_http_client
from .orchestrator import DeliberationSession, PhaseExecutionError, SandboxUnavailableError
from .persistence import PersistenceStore
from .pubsub import EventPubSub, build_pubsub_from_env, configure_pubsub_prefix, get_redis_url
from .registry import load_domain_plugin
from .remote_client import close_remote_sandbox_client
from .safety import SafetyGateBlockedError
from .schemas import PhaseId

logger = logging.getLogger(__name__)
_WORKER_NAMESPACE = "vpi"


def configure_worker_prefix(prefix: str) -> None:
    """Configure runtime worker Redis/PostgreSQL key namespace prefix (default ``'vpi'``)."""
    global _WORKER_NAMESPACE
    clean = (prefix or "vpi").strip().rstrip("_:")
    _WORKER_NAMESPACE = clean or "vpi"
    RedisJobQueue.QUEUE_KEY = f"{_WORKER_NAMESPACE}:jobs:deliberation"
    RedisJobQueue.PROCESSING_KEY = f"{_WORKER_NAMESPACE}:jobs:deliberation:processing"
    RedisJobQueue.QUEUED_SET_KEY = f"{_WORKER_NAMESPACE}:jobs:deliberation:queued"


def get_worker_prefix() -> str:
    """Return active worker key prefix (e.g. ``'vpi:'``)."""
    return f"{_WORKER_NAMESPACE}:"

_REDIS_UNLOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""

_REDIS_RENEW_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    redis.call('EXPIRE', KEYS[1], ARGV[2])
    return 1
end
return 0
"""


def get_worker_mode() -> Literal["inline", "external"]:
    """Return active background execution mode: `inline` (in-process) or `external` (worker queue)."""
    raw = get_env("WORKER_MODE", "").strip().lower()
    if raw == "external":
        return "external"
    return "inline"


@dataclass(frozen=True)
class DeliberationJob:
    """Serializable background job unit for a deliberation session."""

    job_id: str
    session_id: str
    action: Literal["run_all"] = "run_all"
    owner_id: str = "local"
    enqueued_at: str = ""

    @classmethod
    def create(cls, session_id: str, owner_id: str = "local") -> DeliberationJob:
        return cls(
            job_id=uuid.uuid4().hex,
            session_id=session_id,
            action="run_all",
            owner_id=owner_id,
            enqueued_at=datetime.now(UTC).isoformat(),
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str | bytes) -> DeliberationJob:
        text = raw.decode() if isinstance(raw, bytes) else raw
        data = json.loads(text)
        return cls(
            job_id=str(data["job_id"]),
            session_id=str(data["session_id"]),
            action="run_all",
            owner_id=str(data.get("owner_id", "local")),
            enqueued_at=str(data.get("enqueued_at", "")),
        )


def session_advisory_lock_key(session_id: str) -> int:
    """Deterministic signed 64-bit integer key for PostgreSQL `pg_advisory_lock`."""
    digest = hashlib.blake2b(f"{_WORKER_NAMESPACE}:{session_id}".encode(), digest_size=8).digest()
    return int.from_bytes(digest, "big", signed=True)


class SessionLockBackend(Protocol):
    """Distributed per-session mutual-exclusion lock."""

    async def acquire(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool: ...

    async def renew(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool: ...

    async def release(self, session_id: str, owner: str) -> None: ...

    async def is_locked(self, session_id: str) -> bool: ...


class JobQueueBackend(Protocol):
    """Durable or in-memory job queue for `DeliberationJob`s."""

    async def enqueue(self, job: DeliberationJob) -> None: ...

    async def dequeue(self, timeout_seconds: float = 0.5) -> DeliberationJob | None: ...

    async def ack(self, job: DeliberationJob) -> None: ...

    async def mark_cancelled(self, session_id: str) -> None: ...

    async def is_cancelled(self, session_id: str) -> bool: ...

    async def clear_cancelled(self, session_id: str) -> None: ...

    async def pending_count(self) -> int: ...


class InMemorySessionLock:
    """Single-process async lock with TTL expiry (also used for multi-worker tests)."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[str, float]] = {}
        self._mu = asyncio.Lock()

    def _purge_expired(self, now: float) -> None:
        expired = [sid for sid, (_, exp) in self._locks.items() if exp <= now]
        for sid in expired:
            del self._locks[sid]

    async def acquire(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        now = time.monotonic()
        async with self._mu:
            self._purge_expired(now)
            if session_id in self._locks:
                return False
            self._locks[session_id] = (owner, now + max(1.0, ttl_seconds))
            return True

    async def renew(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        now = time.monotonic()
        async with self._mu:
            self._purge_expired(now)
            entry = self._locks.get(session_id)
            if entry is None or entry[0] != owner:
                return False
            self._locks[session_id] = (owner, now + max(1.0, ttl_seconds))
            return True

    async def release(self, session_id: str, owner: str) -> None:
        async with self._mu:
            entry = self._locks.get(session_id)
            if entry is not None and entry[0] == owner:
                del self._locks[session_id]

    async def is_locked(self, session_id: str) -> bool:
        now = time.monotonic()
        async with self._mu:
            self._purge_expired(now)
            return session_id in self._locks


class RedisSessionLock:
    """Redis SET NX EX per-session lock with atomic compare-and-delete release."""

    def __init__(self, redis_url: str | None = None, client: Any | None = None) -> None:
        self._url = (redis_url or "").strip() or get_redis_url()
        self._client = client
        self._unlock_script: Any | None = None
        self._renew_script: Any | None = None

    def _redis(self) -> Any:
        if self._client is None:
            import redis.asyncio as aioredis

            self._client = aioredis.from_url(
                self._url,
                socket_connect_timeout=5.0,
                socket_timeout=10.0,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
            self._unlock_script = None
            self._renew_script = None

    async def acquire(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        ok = await self._redis().set(
            f"{_WORKER_NAMESPACE}:lock:{session_id}",
            owner,
            nx=True,
            ex=max(1, int(ttl_seconds)),
        )
        return bool(ok)

    async def renew(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        client = self._redis()
        if self._renew_script is None:
            self._renew_script = client.register_script(_REDIS_RENEW_LUA)
        res = await self._renew_script(
            keys=[f"{_WORKER_NAMESPACE}:lock:{session_id}"],
            args=[owner, str(max(1, int(ttl_seconds)))],
        )
        return bool(res)

    async def release(self, session_id: str, owner: str) -> None:
        client = self._redis()
        if self._unlock_script is None:
            self._unlock_script = client.register_script(_REDIS_UNLOCK_LUA)
        await self._unlock_script(keys=[f"{_WORKER_NAMESPACE}:lock:{session_id}"], args=[owner])

    async def is_locked(self, session_id: str) -> bool:
        return bool(await self._redis().exists(f"{_WORKER_NAMESPACE}:lock:{session_id}"))


class PostgresAdvisoryLock:
    """PostgreSQL `pg_try_advisory_lock` per-session lock for Redis-free multi-replica setups."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._conns: dict[tuple[str, str], Any] = {}

    async def acquire(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        import psycopg

        key = session_advisory_lock_key(session_id)
        conn = await psycopg.AsyncConnection.connect(self._dsn, autocommit=True)
        try:
            row = await (await conn.execute("SELECT pg_try_advisory_lock(%s)", (key,))).fetchone()
            if row and bool(row[0]):
                self._conns[(session_id, owner)] = conn
                return True
        except BaseException:
            await conn.close()
            raise
        await conn.close()
        return False

    async def renew(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        conn = self._conns.get((session_id, owner))
        if conn is None or getattr(conn, "closed", False):
            self._conns.pop((session_id, owner), None)
            return False
        try:
            await conn.execute("SELECT 1")
            return True
        except Exception:  # noqa: BLE001
            self._conns.pop((session_id, owner), None)
            try:
                await conn.close()
            except Exception:  # noqa: BLE001
                logger.debug("Error closing dead PostgreSQL advisory lock connection", exc_info=True)
            return False

    async def release(self, session_id: str, owner: str) -> None:
        conn = self._conns.pop((session_id, owner), None)
        if conn is not None:
            key = session_advisory_lock_key(session_id)
            try:
                await conn.execute("SELECT pg_advisory_unlock(%s)", (key,))
            finally:
                await conn.close()

    async def close(self) -> None:
        conns = list(self._conns.values())
        self._conns.clear()
        for conn in conns:
            try:
                await conn.close()
            except Exception:  # noqa: BLE001
                logger.debug("Error closing PostgreSQL advisory lock connection", exc_info=True)

    async def is_locked(self, session_id: str) -> bool:
        import psycopg

        key = session_advisory_lock_key(session_id)
        classid = (key >> 32) & 0xFFFFFFFF
        objid = key & 0xFFFFFFFF
        async with await psycopg.AsyncConnection.connect(self._dsn, autocommit=True) as conn:
            row = await (
                await conn.execute(
                    "SELECT EXISTS(SELECT 1 FROM pg_locks WHERE locktype = 'advisory' "
                    "AND objsubid = 1 AND granted = true "
                    "AND database = (SELECT oid FROM pg_database WHERE datname = current_database()) "
                    "AND classid = %s::oid AND objid = %s::oid)",
                    (str(classid), str(objid)),
                )
            ).fetchone()
            return bool(row and row[0])


class InMemoryJobQueue:
    """Async FIFO queue for single-process testing of the external worker lifecycle."""

    def __init__(self) -> None:
        self._q: asyncio.Queue[DeliberationJob] = asyncio.Queue()
        self._queued_sessions: set[str] = set()
        self._cancelled: set[str] = set()

    async def enqueue(self, job: DeliberationJob) -> None:
        if job.session_id in self._queued_sessions:
            return
        self._queued_sessions.add(job.session_id)
        await self._q.put(job)

    async def dequeue(self, timeout_seconds: float = 0.5) -> DeliberationJob | None:
        try:
            job = await asyncio.wait_for(self._q.get(), timeout=timeout_seconds)
            self._queued_sessions.discard(job.session_id)
            return job
        except TimeoutError:
            return None

    async def ack(self, job: DeliberationJob) -> None:
        return None

    async def mark_cancelled(self, session_id: str) -> None:
        self._cancelled.add(session_id)

    async def is_cancelled(self, session_id: str) -> bool:
        return session_id in self._cancelled

    async def clear_cancelled(self, session_id: str) -> None:
        self._cancelled.discard(session_id)

    async def pending_count(self) -> int:
        return self._q.qsize()


class RedisJobQueue:
    """Redis list-backed durable job queue (`RPUSH`/`BLMOVE`) with cancellation flags."""

    QUEUE_KEY = "vpi:jobs:deliberation"
    PROCESSING_KEY = "vpi:jobs:deliberation:processing"
    QUEUED_SET_KEY = "vpi:jobs:deliberation:queued"
    CLAIMED_AT_KEY = "vpi:jobs:deliberation:claimed_at"
    DEFAULT_RECLAIM_GRACE_SECONDS = 20.0
    _ENQUEUE_LUA = (
        "if redis.call('SADD', KEYS[1], ARGV[1]) == 1 then "
        "redis.call('RPUSH', KEYS[2], ARGV[2]) "
        "return 1 end return 0"
    )
    _REQUEUE_ITEM_LUA = (
        "if redis.call('LREM', KEYS[1], 1, ARGV[1]) > 0 then "
        "redis.call('HDEL', KEYS[4], ARGV[3]) "
        "local items = redis.call('LRANGE', KEYS[3], 0, -1) "
        "for _, item in ipairs(items) do "
        "local ok, decoded = pcall(cjson.decode, item) "
        "if ok and type(decoded) == 'table' and decoded['session_id'] == ARGV[2] then "
        "redis.call('SADD', KEYS[2], ARGV[2]) "
        "return 0 end end "
        "redis.call('SADD', KEYS[2], ARGV[2]) "
        "redis.call('LPUSH', KEYS[3], ARGV[1]) "
        "return 1 end return 0"
    )

    def __init__(self, redis_url: str | None = None, client: Any | None = None) -> None:
        self._url = (redis_url or "").strip() or get_redis_url()
        self._client = client
        self._raw_inflight: dict[str, bytes | str] = {}

    def _redis(self) -> Any:
        if self._client is None:
            import redis.asyncio as aioredis

            self._client = aioredis.from_url(
                self._url,
                socket_connect_timeout=5.0,
                socket_timeout=15.0,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def enqueue(self, job: DeliberationJob) -> None:
        client = self._redis()
        payload = job.to_json()
        if hasattr(client, "eval"):
            await client.eval(
                self._ENQUEUE_LUA,
                2,
                self.QUEUED_SET_KEY,
                self.QUEUE_KEY,
                job.session_id,
                payload,
            )
            return
        added = await client.sadd(self.QUEUED_SET_KEY, job.session_id)
        if not added:
            return
        try:
            await client.rpush(self.QUEUE_KEY, payload)
        except Exception:
            await client.srem(self.QUEUED_SET_KEY, job.session_id)
            raise

    async def dequeue(self, timeout_seconds: float = 0.5) -> DeliberationJob | None:
        client = self._redis()
        raw = await client.blmove(
            self.QUEUE_KEY,
            self.PROCESSING_KEY,
            timeout=max(1, min(10, int(timeout_seconds))),
            src="LEFT",
            dest="RIGHT",
        )
        if not raw:
            return None
        try:
            job = DeliberationJob.from_json(raw)
        except (ValueError, KeyError, TypeError):
            logger.error("Discarding malformed/poison job from Redis queue", exc_info=True)
            await client.lrem(self.PROCESSING_KEY, 1, raw)
            return None
        await client.srem(self.QUEUED_SET_KEY, job.session_id)
        if hasattr(client, "hset"):
            await client.hset(self.CLAIMED_AT_KEY, job.job_id, f"{time.time():.6f}")
        self._raw_inflight[job.job_id] = raw
        return job

    async def ack(self, job: DeliberationJob) -> None:
        raw = self._raw_inflight.pop(job.job_id, job.to_json())
        client = self._redis()
        await client.lrem(self.PROCESSING_KEY, 1, raw)
        if hasattr(client, "hdel"):
            await client.hdel(self.CLAIMED_AT_KEY, job.job_id)

    async def requeue_inflight(
        self,
        lock: SessionLockBackend | None = None,
        *,
        grace_seconds: float | None = None,
    ) -> int:
        client = self._redis()
        count = 0
        effective_grace = (
            self.DEFAULT_RECLAIM_GRACE_SECONDS
            if grace_seconds is None
            else max(0.0, float(grace_seconds))
        )
        if lock is not None:
            items = await client.lrange(self.PROCESSING_KEY, 0, -1)
            for raw in reversed(items):
                try:
                    job = DeliberationJob.from_json(raw)
                except (ValueError, KeyError, TypeError):
                    await client.lrem(self.PROCESSING_KEY, 1, raw)
                    continue
                if await lock.is_locked(job.session_id):
                    continue
                if effective_grace > 0.0 and hasattr(client, "hget"):
                    raw_claimed = await client.hget(self.CLAIMED_AT_KEY, job.job_id)
                    if raw_claimed is not None:
                        try:
                            claimed_ts = float(
                                raw_claimed.decode("utf-8")
                                if isinstance(raw_claimed, (bytes, bytearray))
                                else raw_claimed
                            )
                            if (time.time() - claimed_ts) < effective_grace:
                                continue
                        except (TypeError, ValueError):
                            pass
                if hasattr(client, "eval"):
                    requeued = await client.eval(
                        self._REQUEUE_ITEM_LUA,
                        4,
                        self.PROCESSING_KEY,
                        self.QUEUED_SET_KEY,
                        self.QUEUE_KEY,
                        self.CLAIMED_AT_KEY,
                        raw,
                        job.session_id,
                        job.job_id,
                    )
                    if requeued:
                        count += 1
                    continue
                removed = await client.lrem(self.PROCESSING_KEY, 1, raw)
                if not removed:
                    continue
                if hasattr(client, "hdel"):
                    await client.hdel(self.CLAIMED_AT_KEY, job.job_id)
                queued_items = await client.lrange(self.QUEUE_KEY, 0, -1)
                already_queued = False
                for q_raw in queued_items:
                    try:
                        q_job = DeliberationJob.from_json(q_raw)
                        if q_job.session_id == job.session_id:
                            already_queued = True
                            break
                    except (ValueError, KeyError, TypeError):
                        continue
                await client.sadd(self.QUEUED_SET_KEY, job.session_id)
                if not already_queued:
                    try:
                        await client.lpush(self.QUEUE_KEY, raw)
                    except Exception:
                        await client.srem(self.QUEUED_SET_KEY, job.session_id)
                        raise
                    count += 1
            return count
        while True:
            raw = await client.lmove(self.PROCESSING_KEY, self.QUEUE_KEY, src="RIGHT", dest="LEFT")
            if raw is None:
                break
            try:
                job = DeliberationJob.from_json(raw)
                await client.sadd(self.QUEUED_SET_KEY, job.session_id)
                if hasattr(client, "hdel"):
                    await client.hdel(self.CLAIMED_AT_KEY, job.job_id)
            except (ValueError, KeyError, TypeError):
                pass
            count += 1
        return count

    async def mark_cancelled(self, session_id: str) -> None:
        await self._redis().set(f"{_WORKER_NAMESPACE}:cancel:{session_id}", "1", ex=3600)

    async def is_cancelled(self, session_id: str) -> bool:
        return bool(await self._redis().exists(f"{_WORKER_NAMESPACE}:cancel:{session_id}"))

    async def clear_cancelled(self, session_id: str) -> None:
        await self._redis().delete(f"{_WORKER_NAMESPACE}:cancel:{session_id}")

    async def pending_count(self) -> int:
        return int(await self._redis().llen(self.QUEUE_KEY))


class DeliberationWorker:
    """Background worker executing queued deliberation jobs under distributed session locks."""

    def __init__(
        self,
        store: PersistenceStore,
        queue: JobQueueBackend,
        lock: SessionLockBackend,
        pubsub: EventPubSub | None = None,
        *,
        lock_ttl_seconds: float = 300.0,
        pace_seconds: float = 0.05,
        domain_plugin: DomainPlugin | None = None,
    ) -> None:
        self.store = store
        self.queue = queue
        self.lock = lock
        self.pubsub = pubsub
        self.lock_ttl_seconds = lock_ttl_seconds
        self.pace_seconds = pace_seconds
        self.domain_plugin = domain_plugin or load_domain_plugin()
        self._locked_requeues: dict[str, int] = {}

    @staticmethod
    async def _mark_failed_async(session: Any, reason: str) -> None:
        if isinstance(session, DeliberationSession):
            session.mark_failed(reason, flush=False)
            await session._flush_persistence()
        else:
            session.mark_failed(reason)

    async def execute_session_job(
        self,
        session_id: str,
        *,
        stop_event: asyncio.Event | None = None,
        ack_before_unlock: Callable[[], Awaitable[None]] | None = None,
    ) -> Literal["completed", "cancelled", "failed", "not_found", "locked", "interrupted"]:
        """Execute all remaining phases for `session_id` while holding its distributed lock."""
        owner = uuid.uuid4().hex
        acquired = await self.lock.acquire(
            session_id, owner, ttl_seconds=self.lock_ttl_seconds
        )
        if not acquired:
            logger.info("Skipping session job; lock already held", extra={"session_id": session_id})
            return "locked"

        interval = max(0.05, self.lock_ttl_seconds / 3.0)
        cancel_poll_interval = max(0.05, min(1.0, interval))
        lock_lost = asyncio.Event()
        cancelled_mid_phase = asyncio.Event()
        active_phase_task: asyncio.Task[Any] | None = None
        active_session: DeliberationSession | None = None
        outcome: Literal["completed", "cancelled", "failed", "not_found", "locked", "interrupted"] | None = None

        async def _heartbeat() -> None:
            consecutive_errors = 0
            while True:
                await asyncio.sleep(interval)
                try:
                    ok = await self.lock.renew(
                        session_id, owner, ttl_seconds=self.lock_ttl_seconds
                    )
                    consecutive_errors = 0
                    if not ok:
                        logger.error(
                            "Lost distributed session lock ownership; aborting execution",
                            extra={"session_id": session_id},
                        )
                        lock_lost.set()
                        if active_session is not None:
                            active_session._suppress_persistence = True
                        if active_phase_task is not None and not active_phase_task.done():
                            active_phase_task.cancel()
                        return
                except Exception:  # noqa: BLE001
                    consecutive_errors += 1
                    logger.warning(
                        "Failed to renew session lock (%d consecutive)",
                        consecutive_errors,
                        extra={"session_id": session_id},
                        exc_info=True,
                    )
                    if consecutive_errors >= 2:
                        lock_lost.set()
                        if active_session is not None:
                            active_session._suppress_persistence = True
                        if active_phase_task is not None and not active_phase_task.done():
                            active_phase_task.cancel()
                        return

        async def _cancel_watcher() -> None:
            while True:
                await asyncio.sleep(cancel_poll_interval)
                try:
                    if await self.queue.is_cancelled(session_id):
                        cancelled_mid_phase.set()
                        if active_phase_task is not None and not active_phase_task.done():
                            active_phase_task.cancel()
                        return
                except Exception:  # noqa: BLE001
                    logger.debug(
                        "Cancel poll failed in worker",
                        extra={"session_id": session_id},
                        exc_info=True,
                    )

        heartbeat_task = asyncio.create_task(_heartbeat())
        cancel_watch_task = asyncio.create_task(_cancel_watcher())
        try:
            publisher = self.pubsub.publish_sync if self.pubsub is not None else None
            session = await asyncio.to_thread(
                DeliberationSession.restore_from_store,
                session_id=session_id,
                store=self.store,
                pace_seconds=self.pace_seconds,
                event_publisher=publisher,
                domain_plugin=self.domain_plugin,
            )
            if session is None:
                outcome = "not_found"
                return outcome
            active_session = session

            session.failure_reason = None
            try:
                while session.phase != PhaseId.COMPLETED:
                    if lock_lost.is_set():
                        session._suppress_persistence = True
                        outcome = "locked"
                        return outcome
                    if cancelled_mid_phase.is_set() or await self.queue.is_cancelled(session_id):
                        session.mark_cancelled("Cancelled by Seminar Chair", flush=False)
                        await session._flush_persistence()
                        await self.queue.clear_cancelled(session_id)
                        outcome = "cancelled"
                        return outcome
                    if stop_event is not None and stop_event.is_set():
                        await session._flush_persistence()
                        outcome = "interrupted"
                        return outcome
                    active_phase_task = asyncio.create_task(session.advance_one_phase())
                    try:
                        await active_phase_task
                    except asyncio.CancelledError:
                        if lock_lost.is_set():
                            session._suppress_persistence = True
                            outcome = "locked"
                            return outcome
                        if cancelled_mid_phase.is_set():
                            session.mark_cancelled("Cancelled by Seminar Chair", flush=False)
                            await session._flush_persistence()
                            await self.queue.clear_cancelled(session_id)
                            outcome = "cancelled"
                            return outcome
                        raise
                    finally:
                        active_phase_task = None
                    if self.pace_seconds > 0:
                        await asyncio.sleep(self.pace_seconds)
                outcome = "completed"
                return outcome
            except SafetyGateBlockedError as exc:
                logger.warning(
                    "Worker session job blocked by safety policy gate (rule=%s, phase=%s)",
                    exc.rule_id,
                    exc.phase,
                    extra={"session_id": session_id},
                )
                session.report = None
                await session._flush_persistence()
                outcome = "failed"
                return outcome
            except SandboxUnavailableError as exc:
                logger.error(
                    "Worker session job failed due to sandbox outage",
                    extra={"session_id": session_id},
                    exc_info=exc,
                )
                await self._mark_failed_async(
                    session,
                    "Verification sandbox unavailable; resume this session when it is restored.",
                )
                outcome = "failed"
                return outcome
            except PhaseExecutionError as exc:
                logger.error(
                    "Worker session job failed in phase execution",
                    extra={"session_id": session_id},
                    exc_info=exc,
                )
                await self._mark_failed_async(session, str(exc))
                outcome = "failed"
                return outcome
            except Exception as exc:  # noqa: BLE001
                logger.error("Worker session job failed", extra={"session_id": session_id}, exc_info=exc)
                await self._mark_failed_async(
                    session,
                    "An internal error stopped this session. See server logs.",
                )
                outcome = "failed"
                return outcome
        finally:
            heartbeat_task.cancel()
            cancel_watch_task.cancel()
            await asyncio.gather(heartbeat_task, cancel_watch_task, return_exceptions=True)
            if (
                outcome is not None
                and outcome not in ("locked", "interrupted")
                and ack_before_unlock is not None
            ):
                try:
                    await ack_before_unlock()
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "Failed to ack job before releasing session lock",
                        extra={"session_id": session_id},
                        exc_info=True,
                    )
            try:
                await self.lock.release(session_id, owner)
            except Exception:  # noqa: BLE001
                logger.warning(
                    "Failed to release session lock",
                    extra={"session_id": session_id},
                    exc_info=True,
                )

    async def process_one(
        self,
        timeout_seconds: float = 0.5,
        *,
        stop_event: asyncio.Event | None = None,
    ) -> str | None:
        """Dequeue and execute at most one job; returns outcome or None if queue was empty."""
        job = await self.queue.dequeue(timeout_seconds=timeout_seconds)
        if job is None:
            return None
        outcome: str | None = None
        acked = False

        async def _ack_once() -> None:
            nonlocal acked
            if not acked:
                acked = True
                await self.queue.ack(job)

        try:
            if getattr(self.execute_session_job, "__func__", None) is DeliberationWorker.execute_session_job:
                outcome = await self.execute_session_job(
                    job.session_id,
                    stop_event=stop_event,
                    ack_before_unlock=_ack_once,
                )
            else:
                outcome = await self.execute_session_job(job.session_id)
            return outcome
        finally:
            if outcome is not None:
                if outcome == "interrupted":
                    await self.queue.enqueue(job)
                    await _ack_once()
                elif outcome == "locked":
                    attempts = self._locked_requeues.get(job.session_id, 0)
                    max_attempts = 30 if self.pace_seconds > 0 else 10
                    if attempts < max_attempts and not await self.queue.is_cancelled(job.session_id):
                        self._locked_requeues[job.session_id] = attempts + 1
                        base_delay = 0.05 if self.pace_seconds == 0 else 0.5
                        await asyncio.sleep(min(5.0, base_delay * (attempts + 1)))
                        await self.queue.enqueue(job)
                    else:
                        self._locked_requeues.pop(job.session_id, None)
                    await _ack_once()
                else:
                    self._locked_requeues.pop(job.session_id, None)
                    await _ack_once()
            elif isinstance(self.queue, RedisJobQueue):
                self.queue._raw_inflight.pop(job.job_id, None)

    async def run_forever(self, stop_event: asyncio.Event | None = None) -> None:
        """Continuously process queued jobs until `stop_event` is set, with transient error backoff."""
        backoff = 0.5
        sweep_interval = max(10.0, min(60.0, self.lock_ttl_seconds / 5.0))
        last_sweep = time.monotonic()
        needs_recovery_sweep = False
        while stop_event is None or not stop_event.is_set():
            try:
                now = time.monotonic()
                if (
                    (needs_recovery_sweep or (now - last_sweep) >= sweep_interval)
                    and hasattr(self.queue, "requeue_inflight")
                ):
                    try:
                        requeued = await self.queue.requeue_inflight(lock=self.lock)
                        if requeued:
                            logger.info("Requeued %d orphaned inflight job(s)", requeued)
                    except Exception:  # noqa: BLE001
                        logger.warning("Periodic inflight job sweep failed", exc_info=True)
                    last_sweep = now
                    needs_recovery_sweep = False
                await self.process_one(timeout_seconds=0.5, stop_event=stop_event)
                backoff = 0.5
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                needs_recovery_sweep = True
                logger.error(
                    "Worker loop error; retrying in %.1fs",
                    backoff,
                    exc_info=True,
                )
                await asyncio.sleep(backoff)
                backoff = min(10.0, backoff * 2.0)


async def run_session_job(ctx: dict[str, Any], session_id: str) -> str:
    """ARQ-compatible task entrypoint delegating to `DeliberationWorker`."""
    plugin = ctx.get("domain_plugin") or load_domain_plugin()
    configure_worker_prefix(plugin.manifest.namespace_prefix)
    configure_pubsub_prefix(plugin.manifest.namespace_prefix)
    store = ctx.get("store") or PersistenceStore(domain_plugin=plugin)
    queue = ctx.get("queue")
    if queue is None:
        queue = RedisJobQueue() if get_redis_url() else InMemoryJobQueue()
    lock = ctx.get("lock") or RedisSessionLock()
    pubsub = ctx.get("pubsub")
    worker = DeliberationWorker(
        store=store,
        queue=queue,
        lock=lock,
        pubsub=pubsub,
        domain_plugin=plugin,
    )
    return await worker.execute_session_job(session_id)


async def _arq_on_startup(ctx: dict[str, Any]) -> None:
    validate_verifier_settings()
    plugin = load_domain_plugin()
    configure_worker_prefix(plugin.manifest.namespace_prefix)
    configure_pubsub_prefix(plugin.manifest.namespace_prefix)
    redis_url = get_redis_url()
    ctx["domain_plugin"] = plugin
    ctx["store"] = PersistenceStore(domain_plugin=plugin)
    ctx["queue"] = RedisJobQueue(redis_url=redis_url) if redis_url else InMemoryJobQueue()
    ctx["lock"] = RedisSessionLock(redis_url=redis_url) if redis_url else InMemorySessionLock()
    ctx["pubsub"] = build_pubsub_from_env()


async def _arq_on_shutdown(ctx: dict[str, Any]) -> None:
    for key in ("pubsub", "queue", "lock"):
        backend = ctx.get(key)
        close_fn = getattr(backend, "close", None)
        if callable(close_fn):
            try:
                res = close_fn()
                if asyncio.iscoroutine(res):
                    await res
            except Exception:  # noqa: BLE001
                logger.debug("Error closing ARQ %s backend", key, exc_info=True)
    try:
        await close_shared_http_client()
    except Exception:  # noqa: BLE001
        logger.debug("Error closing shared HTTP client in ARQ shutdown", exc_info=True)
    try:
        close_remote_sandbox_client()
    except Exception:  # noqa: BLE001
        logger.debug("Error closing remote sandbox client in ARQ shutdown", exc_info=True)
    store = ctx.get("store")
    if store is not None:
        store.close()


class WorkerSettings:
    """ARQ worker configuration (`arq backend.worker.WorkerSettings`)."""

    functions = [run_session_job]
    on_startup = _arq_on_startup
    on_shutdown = _arq_on_shutdown


async def _run_cli_worker() -> None:  # pragma: no cover - CLI entrypoint
    validate_verifier_settings()
    plugin = load_domain_plugin()
    configure_worker_prefix(plugin.manifest.namespace_prefix)
    configure_pubsub_prefix(plugin.manifest.namespace_prefix)
    store = PersistenceStore(domain_plugin=plugin)
    redis_url = get_redis_url()
    if not redis_url:
        raise RuntimeError("VPI_REDIS_URL must be set to run the standalone worker.")
    pubsub = build_pubsub_from_env()
    queue = RedisJobQueue(redis_url=redis_url)
    lock = RedisSessionLock(redis_url=redis_url)
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError):
            pass
    worker = DeliberationWorker(
        store=store,
        queue=queue,
        lock=lock,
        pubsub=pubsub,
        domain_plugin=plugin,
    )
    try:
        try:
            requeued = await queue.requeue_inflight(lock=lock)
            if requeued:
                logger.info("Requeued %d orphaned inflight job(s) on worker startup", requeued)
        except Exception:  # noqa: BLE001
            logger.warning("Failed to requeue orphaned inflight jobs on startup", exc_info=True)
        await worker.run_forever(stop_event=stop_event)
    finally:
        if pubsub is not None:
            await pubsub.close()
        await queue.close()
        await lock.close()
        try:
            await close_shared_http_client()
        except Exception:  # noqa: BLE001
            logger.debug("Failed to close shared HTTP client on worker exit", exc_info=True)
        try:
            close_remote_sandbox_client()
        except Exception:  # noqa: BLE001
            logger.debug("Failed to close remote sandbox client on worker exit", exc_info=True)
        store.close()


if __name__ == "__main__":  # pragma: no cover - CLI entrypoint
    asyncio.run(_run_cli_worker())
