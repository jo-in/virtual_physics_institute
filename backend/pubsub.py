"""Cross-replica `WorldEvent` pub/sub fanout (in-memory, Redis, PostgreSQL LISTEN/NOTIFY)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any, Protocol

from .orchestrator.session import TooManySubscribersError, get_max_sse_per_session
from .schemas import WorldEvent

logger = logging.getLogger(__name__)

_SESSION_ID_RE = re.compile(r"^[a-f0-9]{10,32}$")


def session_channel(session_id: str) -> str:
    """Redis channel name for a session's event stream."""
    return f"vpi:events:{session_id}"


def postgres_channel(session_id: str) -> str:
    """PostgreSQL NOTIFY channel (identifier-safe) for a session's event stream."""
    if not _SESSION_ID_RE.match(session_id):
        raise ValueError("Invalid session id for pub/sub channel")
    return f"vpi_events_{session_id}"


class EventPubSub(Protocol):
    """Contract for publishing and subscribing to live session events across processes."""

    def publish_sync(self, session_id: str, event: WorldEvent) -> None: ...

    async def publish(self, session_id: str, event: WorldEvent) -> None: ...

    async def subscribe(self, session_id: str, *, maxsize: int = 256) -> asyncio.Queue[WorldEvent]: ...

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue[WorldEvent]) -> None: ...

    async def close(self) -> None: ...


class _LocalFanout:
    """Shared bounded-queue bookkeeping used by every backend."""

    def __init__(self) -> None:
        self._subs: dict[str, list[asyncio.Queue[WorldEvent]]] = {}

    def add(self, session_id: str, maxsize: int) -> asyncio.Queue[WorldEvent]:
        subs = self._subs.setdefault(session_id, [])
        if len(subs) >= get_max_sse_per_session():
            raise TooManySubscribersError(
                "Too many active SSE subscribers for this session; close another tab and retry."
            )
        q: asyncio.Queue[WorldEvent] = asyncio.Queue(maxsize=maxsize)
        subs.append(q)
        return q

    def remove(self, session_id: str, q: asyncio.Queue[WorldEvent]) -> bool:
        """Remove a queue; return True when the session has no subscribers left."""
        subs = self._subs.get(session_id, [])
        if q in subs:
            subs.remove(q)
        if not subs:
            self._subs.pop(session_id, None)
            return True
        return False

    def deliver(self, session_id: str, event: WorldEvent) -> None:
        for q in list(self._subs.get(session_id, [])):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                self.remove(session_id, q)
                logger.warning("Dropped slow pub/sub subscriber", extra={"session_id": session_id})

    def has(self, session_id: str) -> bool:
        return bool(self._subs.get(session_id))


class InMemoryPubSub:
    """Single-process broker; also lets tests simulate several replicas sharing one bus."""

    def __init__(self) -> None:
        self._fanout = _LocalFanout()
        self._loops: dict[int, asyncio.AbstractEventLoop] = {}

    def publish_sync(self, session_id: str, event: WorldEvent) -> None:
        self._fanout.deliver(session_id, event)

    async def publish(self, session_id: str, event: WorldEvent) -> None:
        self._fanout.deliver(session_id, event)

    async def subscribe(self, session_id: str, *, maxsize: int = 256) -> asyncio.Queue[WorldEvent]:
        return self._fanout.add(session_id, maxsize)

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue[WorldEvent]) -> None:
        self._fanout.remove(session_id, queue)

    async def close(self) -> None:
        self._fanout = _LocalFanout()


class RedisPubSub:
    """Redis Pub/Sub backend: events published by any process reach SSE clients on any replica."""

    def __init__(self, redis_url: str, client: Any | None = None) -> None:
        self._url = redis_url
        self._client = client
        self._fanout = _LocalFanout()
        self._listeners: dict[str, asyncio.Task[None]] = {}
        self._pending: set[asyncio.Task[None]] = set()

    def _redis(self) -> Any:
        if self._client is None:
            try:
                import redis.asyncio as aioredis
            except ImportError as exc:  # pragma: no cover - depends on optional extra
                raise RuntimeError("RedisPubSub requires the 'scale' extra (pip install redis)") from exc
            self._client = aioredis.from_url(self._url)
        return self._client

    async def publish(self, session_id: str, event: WorldEvent) -> None:
        await self._redis().publish(session_channel(session_id), event.model_dump_json())

    def publish_sync(self, session_id: str, event: WorldEvent) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.publish(session_id, event))
        self._pending.add(task)
        task.add_done_callback(self._on_publish_done)

    def _on_publish_done(self, task: asyncio.Task[None]) -> None:
        self._pending.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.warning("Redis publish failed", exc_info=task.exception())

    async def _listen(self, session_id: str) -> None:
        pubsub = self._redis().pubsub()
        await pubsub.subscribe(session_channel(session_id))
        try:
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                try:
                    event = WorldEvent.model_validate_json(message["data"])
                except Exception:  # noqa: BLE001
                    logger.warning("Ignoring malformed pub/sub payload", exc_info=True)
                    continue
                self._fanout.deliver(session_id, event)
        finally:
            await pubsub.unsubscribe(session_channel(session_id))
            await pubsub.close()

    async def subscribe(self, session_id: str, *, maxsize: int = 256) -> asyncio.Queue[WorldEvent]:
        q = self._fanout.add(session_id, maxsize)
        if session_id not in self._listeners:
            self._listeners[session_id] = asyncio.create_task(self._listen(session_id))
        return q

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue[WorldEvent]) -> None:
        if self._fanout.remove(session_id, queue):
            task = self._listeners.pop(session_id, None)
            if task is not None:
                task.cancel()

    async def close(self) -> None:
        for task in list(self._listeners.values()):
            task.cancel()
        self._listeners.clear()
        if self._client is not None:
            await self._client.aclose()
            self._client = None


class PostgresNotifyPubSub:
    """PostgreSQL LISTEN/NOTIFY backend for Redis-free multi-replica deployments."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._fanout = _LocalFanout()
        self._listeners: dict[str, asyncio.Task[None]] = {}
        self._pending: set[asyncio.Task[None]] = set()
        self._pub_conn: Any | None = None
        self._pub_lock = asyncio.Lock()

    async def publish(self, session_id: str, event: WorldEvent) -> None:
        import psycopg

        channel = postgres_channel(session_id)
        payload = event.model_dump_json()
        # NOTIFY payloads are capped at ~8 kB; oversized events are replayed from the store instead.
        if len(payload.encode()) > 7500:
            payload = event.model_copy(update={"payload": {"truncated": True}}).model_dump_json()
        async with self._pub_lock:
            if self._pub_conn is None or getattr(self._pub_conn, "closed", False):
                self._pub_conn = await psycopg.AsyncConnection.connect(
                    self._dsn, autocommit=True
                )
            try:
                await self._pub_conn.execute("SELECT pg_notify(%s, %s)", (channel, payload))
            except Exception:
                try:
                    await self._pub_conn.close()
                except Exception:  # noqa: BLE001
                    logger.debug("Error closing stale PostgreSQL notify connection", exc_info=True)
                self._pub_conn = await psycopg.AsyncConnection.connect(
                    self._dsn, autocommit=True
                )
                await self._pub_conn.execute("SELECT pg_notify(%s, %s)", (channel, payload))

    def publish_sync(self, session_id: str, event: WorldEvent) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.publish(session_id, event))
        self._pending.add(task)
        task.add_done_callback(self._on_publish_done)

    def _on_publish_done(self, task: asyncio.Task[None]) -> None:
        self._pending.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.warning("PostgreSQL publish failed", exc_info=task.exception())

    async def _listen(self, session_id: str) -> None:
        import psycopg
        from psycopg import sql

        channel = postgres_channel(session_id)
        async with await psycopg.AsyncConnection.connect(self._dsn, autocommit=True) as conn:
            await conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(channel)))
            async for notify in conn.notifies():
                try:
                    event = WorldEvent.model_validate_json(notify.payload)
                except Exception:  # noqa: BLE001
                    logger.warning("Ignoring malformed PostgreSQL notify payload", exc_info=True)
                    continue
                self._fanout.deliver(session_id, event)

    async def subscribe(self, session_id: str, *, maxsize: int = 256) -> asyncio.Queue[WorldEvent]:
        q = self._fanout.add(session_id, maxsize)
        if session_id not in self._listeners:
            self._listeners[session_id] = asyncio.create_task(self._listen(session_id))
        return q

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue[WorldEvent]) -> None:
        if self._fanout.remove(session_id, queue):
            task = self._listeners.pop(session_id, None)
            if task is not None:
                task.cancel()

    async def close(self) -> None:
        for task in list(self._listeners.values()):
            task.cancel()
        self._listeners.clear()
        async with self._pub_lock:
            if self._pub_conn is not None:
                await self._pub_conn.close()
                self._pub_conn = None


def get_redis_url() -> str:
    return os.environ.get("VPI_REDIS_URL", "").strip()


def build_pubsub_from_env() -> EventPubSub | None:
    """Return a Redis pub/sub when `VPI_REDIS_URL` is set and `redis` is installed."""
    url = get_redis_url()
    if not url:
        return None
    try:
        import redis.asyncio  # noqa: F401
    except ImportError:
        logger.warning("VPI_REDIS_URL is set but the 'redis' package is not installed; pub/sub disabled")
        return None
    return RedisPubSub(url)
