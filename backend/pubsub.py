"""Cross-replica `WorldEvent` pub/sub fanout (in-memory, Redis, PostgreSQL LISTEN/NOTIFY)."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Protocol

from .core.env import get_env
from .orchestrator.session import TooManySubscribersError, get_max_sse_per_session
from .schemas import WorldEvent

logger = logging.getLogger(__name__)

_SESSION_ID_RE = re.compile(r"^[a-f0-9]{10,32}$")
_PUBSUB_NAMESPACE = "vpi"


def configure_pubsub_prefix(prefix: str) -> None:
    """Configure runtime pub/sub channel namespace prefix (default ``'vpi'``)."""
    global _PUBSUB_NAMESPACE
    clean = (prefix or "vpi").strip().rstrip("_:")
    _PUBSUB_NAMESPACE = clean or "vpi"


def get_pubsub_prefix() -> str:
    """Return active PostgreSQL pub/sub channel prefix (e.g. ``'vpi_events_'``)."""
    return f"{_PUBSUB_NAMESPACE}_events_"


def session_channel(session_id: str) -> str:
    """Redis channel name for a session's event stream."""
    return f"{_PUBSUB_NAMESPACE}:events:{session_id}"


def postgres_channel(session_id: str) -> str:
    """PostgreSQL NOTIFY channel (identifier-safe) for a session's event stream."""
    if not _SESSION_ID_RE.match(session_id):
        raise ValueError("Invalid session id for pub/sub channel")
    return f"{_PUBSUB_NAMESPACE}_events_{session_id}"


class EventPubSub(Protocol):
    """Contract for publishing and subscribing to live session events across processes."""

    def publish_sync(self, session_id: str, event: WorldEvent) -> None: ...

    async def publish(self, session_id: str, event: WorldEvent) -> None: ...

    async def subscribe(self, session_id: str, *, maxsize: int = 256) -> asyncio.Queue[WorldEvent | None]: ...

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue[WorldEvent | None]) -> None: ...

    async def close(self) -> None: ...


class _LocalFanout:
    """Shared bounded-queue bookkeeping used by every backend."""

    def __init__(self) -> None:
        self._subs: dict[str, list[asyncio.Queue[WorldEvent | None]]] = {}

    def add(self, session_id: str, maxsize: int) -> asyncio.Queue[WorldEvent | None]:
        subs = self._subs.setdefault(session_id, [])
        if len(subs) >= get_max_sse_per_session():
            raise TooManySubscribersError(
                "Too many active SSE subscribers for this session; close another tab and retry."
            )
        q: asyncio.Queue[WorldEvent | None] = asyncio.Queue(maxsize=maxsize)
        subs.append(q)
        return q

    def remove(self, session_id: str, q: asyncio.Queue[WorldEvent | None]) -> bool:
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
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    q.put_nowait(None)
                except asyncio.QueueFull:
                    pass
                self.remove(session_id, q)
                logger.warning("Dropped slow pub/sub subscriber", extra={"session_id": session_id})

    def has(self, session_id: str) -> bool:
        return bool(self._subs.get(session_id))


class InMemoryPubSub:
    """Single-process broker; also lets tests simulate several replicas sharing one bus."""

    def __init__(self) -> None:
        self._fanout = _LocalFanout()

    def publish_sync(self, session_id: str, event: WorldEvent) -> None:
        self._fanout.deliver(session_id, event)

    async def publish(self, session_id: str, event: WorldEvent) -> None:
        self._fanout.deliver(session_id, event)

    async def subscribe(self, session_id: str, *, maxsize: int = 256) -> asyncio.Queue[WorldEvent | None]:
        return self._fanout.add(session_id, maxsize)

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue[WorldEvent | None]) -> None:
        self._fanout.remove(session_id, queue)

    async def close(self) -> None:
        self._fanout = _LocalFanout()


class RedisPubSub:
    """Redis Pub/Sub backend: events published by any process reach SSE clients on any replica."""

    def __init__(self, redis_url: str, client: Any | None = None) -> None:
        self._url = redis_url
        self._client = client
        self._listen_client: Any | None = client
        self._fanout = _LocalFanout()
        self._listeners: dict[str, asyncio.Task[None]] = {}
        self._listener_ready: dict[str, asyncio.Event] = {}
        self._listener_subscribed: dict[str, bool] = {}
        self._pub_queue: asyncio.Queue[tuple[str, WorldEvent]] | None = None
        self._pub_task: asyncio.Task[None] | None = None

    def _redis(self) -> Any:
        if self._client is None:
            try:
                import redis.asyncio as aioredis
            except ImportError as exc:  # pragma: no cover - depends on optional extra
                raise RuntimeError("RedisPubSub requires the 'scale' extra (pip install redis)") from exc
            self._client = aioredis.from_url(
                self._url,
                socket_connect_timeout=5.0,
                socket_timeout=10.0,
            )
        return self._client

    def _redis_listener(self) -> Any:
        if self._listen_client is None:
            try:
                import redis.asyncio as aioredis
            except ImportError as exc:  # pragma: no cover - depends on optional extra
                raise RuntimeError("RedisPubSub requires the 'scale' extra (pip install redis)") from exc
            self._listen_client = aioredis.from_url(
                self._url,
                socket_connect_timeout=5.0,
                socket_timeout=None,
            )
        return self._listen_client

    async def publish(self, session_id: str, event: WorldEvent) -> None:
        await self._redis().publish(session_channel(session_id), event.model_dump_json())

    async def _publish_loop(self) -> None:
        queue = self._pub_queue
        if queue is None:
            return
        while True:
            session_id, event = await queue.get()
            try:
                await self.publish(session_id, event)
            except Exception:  # noqa: BLE001
                logger.warning("Redis publish failed", extra={"session_id": session_id}, exc_info=True)
            finally:
                queue.task_done()

    def publish_sync(self, session_id: str, event: WorldEvent) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._pub_queue is None:
            self._pub_queue = asyncio.Queue(maxsize=1024)
        if self._pub_task is None or self._pub_task.done():
            self._pub_task = loop.create_task(self._publish_loop())
        try:
            self._pub_queue.put_nowait((session_id, event))
        except asyncio.QueueFull:
            logger.warning(
                "Dropping Redis pub/sub publish after queue overflow",
                extra={"session_id": session_id, "event_seq": event.seq},
            )

    async def _listen(self, session_id: str, ready: asyncio.Event) -> None:
        channel = session_channel(session_id)
        backoff = 0.25
        try:
            while self._fanout.has(session_id):
                pubsub = self._redis_listener().pubsub()
                try:
                    await pubsub.subscribe(channel)
                    self._listener_subscribed[session_id] = True
                    ready.set()
                    backoff = 0.25
                    async for message in pubsub.listen():
                        if message.get("type") != "message":
                            continue
                        try:
                            event = WorldEvent.model_validate_json(message["data"])
                        except Exception:  # noqa: BLE001
                            logger.warning("Ignoring malformed pub/sub payload", exc_info=True)
                            continue
                        self._fanout.deliver(session_id, event)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "Redis pub/sub listener error; reconnecting",
                        extra={"session_id": session_id},
                        exc_info=True,
                    )
                finally:
                    try:
                        await pubsub.unsubscribe(channel)
                    except Exception:  # noqa: BLE001
                        logger.debug("Redis pubsub unsubscribe failed", exc_info=True)
                    try:
                        await pubsub.close()
                    except Exception:  # noqa: BLE001
                        logger.debug("Redis pubsub close failed", exc_info=True)
                if not self._fanout.has(session_id):
                    break
                await asyncio.sleep(backoff)
                backoff = min(5.0, backoff * 2.0)
        finally:
            ready.set()
            if self._listeners.get(session_id) is asyncio.current_task():
                self._listeners.pop(session_id, None)
            if self._listener_ready.get(session_id) is ready:
                self._listener_ready.pop(session_id, None)
                self._listener_subscribed.pop(session_id, None)

    async def subscribe(self, session_id: str, *, maxsize: int = 256) -> asyncio.Queue[WorldEvent | None]:
        q = self._fanout.add(session_id, maxsize)
        existing = self._listeners.get(session_id)
        if existing is None or existing.done():
            ready = asyncio.Event()
            self._listener_ready[session_id] = ready
            self._listener_subscribed[session_id] = False
            self._listeners[session_id] = asyncio.create_task(self._listen(session_id, ready))
        else:
            ready = self._listener_ready.setdefault(session_id, asyncio.Event())
        try:
            await asyncio.wait_for(ready.wait(), timeout=5.0)
            listener_task = self._listeners.get(session_id)
            if not self._listener_subscribed.get(session_id) and (
                listener_task is None or listener_task.done()
            ):
                raise RuntimeError("Pub/sub listener exited before subscribing")
        except BaseException:
            await self.unsubscribe(session_id, q)
            raise
        return q

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue[WorldEvent | None]) -> None:
        if self._fanout.remove(session_id, queue):
            task = self._listeners.pop(session_id, None)
            self._listener_ready.pop(session_id, None)
            self._listener_subscribed.pop(session_id, None)
            if task is not None:
                task.cancel()

    async def close(self) -> None:
        if (
            self._pub_queue is not None
            and self._pub_task is not None
            and not self._pub_task.done()
        ):
            try:
                await asyncio.wait_for(self._pub_queue.join(), timeout=2.0)
            except TimeoutError:
                pass
        tasks: list[asyncio.Task[None]] = list(self._listeners.values())
        if self._pub_task is not None and not self._pub_task.done():
            tasks.append(self._pub_task)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._listeners.clear()
        self._listener_ready.clear()
        self._listener_subscribed.clear()
        self._pub_task = None
        self._pub_queue = None
        if self._listen_client is not None and self._listen_client is not self._client:
            await self._listen_client.aclose()
        self._listen_client = None
        if self._client is not None:
            await self._client.aclose()
            self._client = None


class PostgresNotifyPubSub:
    """PostgreSQL LISTEN/NOTIFY backend for Redis-free multi-replica deployments."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._fanout = _LocalFanout()
        self._listeners: dict[str, asyncio.Task[None]] = {}
        self._listener_ready: dict[str, asyncio.Event] = {}
        self._listener_subscribed: dict[str, bool] = {}
        self._pub_queue: asyncio.Queue[tuple[str, WorldEvent]] | None = None
        self._pub_task: asyncio.Task[None] | None = None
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

    async def _publish_loop(self) -> None:
        queue = self._pub_queue
        if queue is None:
            return
        while True:
            session_id, event = await queue.get()
            try:
                await self.publish(session_id, event)
            except Exception:  # noqa: BLE001
                logger.warning("PostgreSQL publish failed", extra={"session_id": session_id}, exc_info=True)
            finally:
                queue.task_done()

    def publish_sync(self, session_id: str, event: WorldEvent) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._pub_queue is None:
            self._pub_queue = asyncio.Queue(maxsize=1024)
        if self._pub_task is None or self._pub_task.done():
            self._pub_task = loop.create_task(self._publish_loop())
        try:
            self._pub_queue.put_nowait((session_id, event))
        except asyncio.QueueFull:
            logger.warning(
                "Dropping PostgreSQL pub/sub publish after queue overflow",
                extra={"session_id": session_id, "event_seq": event.seq},
            )

    async def _listen(self, session_id: str, ready: asyncio.Event) -> None:
        import psycopg
        from psycopg import sql

        channel = postgres_channel(session_id)
        backoff = 0.25
        try:
            while self._fanout.has(session_id):
                try:
                    async with await psycopg.AsyncConnection.connect(self._dsn, autocommit=True) as conn:
                        await conn.execute(sql.SQL("LISTEN {}").format(sql.Identifier(channel)))
                        self._listener_subscribed[session_id] = True
                        ready.set()
                        backoff = 0.25
                        async for notify in conn.notifies():
                            try:
                                event = WorldEvent.model_validate_json(notify.payload)
                            except Exception:  # noqa: BLE001
                                logger.warning("Ignoring malformed PostgreSQL notify payload", exc_info=True)
                                continue
                            self._fanout.deliver(session_id, event)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "PostgreSQL LISTEN listener error; reconnecting",
                        extra={"session_id": session_id},
                        exc_info=True,
                    )
                if not self._fanout.has(session_id):
                    break
                await asyncio.sleep(backoff)
                backoff = min(5.0, backoff * 2.0)
        finally:
            ready.set()
            if self._listeners.get(session_id) is asyncio.current_task():
                self._listeners.pop(session_id, None)
            if self._listener_ready.get(session_id) is ready:
                self._listener_ready.pop(session_id, None)
                self._listener_subscribed.pop(session_id, None)

    async def subscribe(self, session_id: str, *, maxsize: int = 256) -> asyncio.Queue[WorldEvent | None]:
        q = self._fanout.add(session_id, maxsize)
        existing = self._listeners.get(session_id)
        if existing is None or existing.done():
            ready = asyncio.Event()
            self._listener_ready[session_id] = ready
            self._listener_subscribed[session_id] = False
            self._listeners[session_id] = asyncio.create_task(self._listen(session_id, ready))
        else:
            ready = self._listener_ready.setdefault(session_id, asyncio.Event())
        try:
            await asyncio.wait_for(ready.wait(), timeout=5.0)
            listener_task = self._listeners.get(session_id)
            if not self._listener_subscribed.get(session_id) and (
                listener_task is None or listener_task.done()
            ):
                raise RuntimeError("Pub/sub listener exited before subscribing")
        except BaseException:
            await self.unsubscribe(session_id, q)
            raise
        return q

    async def unsubscribe(self, session_id: str, queue: asyncio.Queue[WorldEvent | None]) -> None:
        if self._fanout.remove(session_id, queue):
            task = self._listeners.pop(session_id, None)
            self._listener_ready.pop(session_id, None)
            self._listener_subscribed.pop(session_id, None)
            if task is not None:
                task.cancel()

    async def close(self) -> None:
        if (
            self._pub_queue is not None
            and self._pub_task is not None
            and not self._pub_task.done()
        ):
            try:
                await asyncio.wait_for(self._pub_queue.join(), timeout=2.0)
            except TimeoutError:
                pass
        tasks: list[asyncio.Task[None]] = list(self._listeners.values())
        if self._pub_task is not None and not self._pub_task.done():
            tasks.append(self._pub_task)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._listeners.clear()
        self._listener_ready.clear()
        self._listener_subscribed.clear()
        self._pub_task = None
        self._pub_queue = None
        async with self._pub_lock:
            if self._pub_conn is not None:
                await self._pub_conn.close()
                self._pub_conn = None


def get_redis_url() -> str:
    return get_env("REDIS_URL", "").strip()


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
