"""FastAPI REST + SSE application with SQLite/PostgreSQL Event Store, Restart Hydration & MCTS Branching."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import secrets
import uuid
import weakref
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import ExitStack, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import httpx
from agentic_science_sandbox.sandbox import (
    UnsafeVerificationCodeError,
    get_verifier_mode,
    validate_verifier_settings,
)
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as FastAPIPath
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from .auth_sessions import AuthSessionStore, hash_secret
from .budget import QuotaExhaustedError
from .contracts import DomainPlugin
from .env import get_env
from .llm_provider import (
    DECORRELATION_PRESET_SPECS,
    close_shared_http_client,
    resolve_agent_llm_configs,
    test_llm_connection,
)
from .logging_config import RequestCorrelationMiddleware, configure_logging
from .metrics import (
    configure_metrics_prefix,
    dec_sse_streams,
    inc_sse_streams,
    metrics_enabled,
    render_metrics,
    set_active_sessions,
)
from .oidc import (
    OIDCAccessDeniedError,
    OIDCConfigError,
    OIDCError,
    get_oidc_client,
    new_pkce_pair,
    principal_from_claims,
    safe_next_path,
    validate_oidc_settings,
)
from .orchestrator import (
    DeliberationSession,
    PhaseExecutionError,
    SandboxUnavailableError,
    TooManySubscribersError,
)
from .orchestrator.roles import missing_required_roles
from .paper_resolver import PaperResolutionError, resolve_paper_from_url
from .persistence import PersistenceStore
from .pubsub import EventPubSub, build_pubsub_from_env, configure_pubsub_prefix, get_redis_url
from .registry import PluginNotFoundError, load_domain_plugin
from .remote_client import check_remote_sandbox_health, close_remote_sandbox_client
from .resources import resolve_bundled_static_dir
from .run_limits import (
    effective_usd_budget,
    get_max_active_runs_global,
    get_max_active_runs_per_user,
)
from .safety import SafetyGateBlockedError
from .schemas import (
    DEFAULT_ROSTER,
    PROJECT_ID_PATTERN,
    AddReferenceRequest,
    AgentProfile,
    ChairDirectiveRequest,
    CreateProjectRequest,
    CreateResearcherRequest,
    CreateSessionRequest,
    ForkBranchRequest,
    MCTSRolloutRequest,
    PhaseId,
    TestLLMConnectionRequest,
    UpdateProjectRequest,
    WorldEvent,
)
from .security import (
    SESSION_COOKIE_NAME,
    BodySizeLimitMiddleware,
    Principal,
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
    TrustedHostGuardMiddleware,
    assert_session_access,
    auth_is_configured,
    authenticate_token,
    configure_cookie_prefix,
    cookie_secure_flag,
    docs_enabled,
    effective_request_scheme,
    enforce_same_origin_for_cookie_auth,
    extract_client_ip,
    get_session_cookie_name,
    limit_session_creation,
    oidc_enabled,
    require_api_access,
    resolve_session_principal,
    server_key_allowed_for,
    set_session_lookup,
    validate_api_tokens_settings,
)
from .worker import (
    DeliberationJob,
    InMemoryJobQueue,
    InMemorySessionLock,
    JobQueueBackend,
    RedisJobQueue,
    RedisSessionLock,
    SessionLockBackend,
    configure_worker_prefix,
    get_worker_mode,
)

logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent
_RESOURCE_EXIT_STACK = ExitStack()
STATIC_DIR = resolve_bundled_static_dir(_RESOURCE_EXIT_STACK, "agentic_science_core", "static") or (
    BASE_DIR / "static"
)


def _detect_active_toolchains() -> dict[str, Any]:
    if ACTIVE_DOMAIN_PLUGIN is not None:
        hook = getattr(ACTIVE_DOMAIN_PLUGIN, "detect_toolchains", None)
        if callable(hook):
            return dict(hook())
    try:
        from agentic_science_sandbox.registry import get_default_registry

        return get_default_registry().detect_toolchains()
    except Exception:  # noqa: BLE001
        return {}


def detect_prover_toolchains() -> dict[str, Any]:
    """Compatibility wrapper returning active domain verifier toolchains."""
    return _detect_active_toolchains()
DEFAULT_MAX_CACHED_SESSIONS = 64
_SESSION_ID_RE = r"^[a-f0-9]{10,32}$"
SessionIdPath = Annotated[str, FastAPIPath(pattern=_SESSION_ID_RE)]
CurrentPrincipal = Annotated[Principal, Depends(require_api_access)]


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Configure logging, optional scaling backends, then clean up on shutdown."""
    global EVENT_PUBSUB, JOB_QUEUE, SESSION_LOCK
    extra_log_roots = (
        (type(ACTIVE_DOMAIN_PLUGIN).__module__.split(".", 1)[0],)
        if ACTIVE_DOMAIN_PLUGIN is not None
        else ()
    )
    configure_logging(extra_roots=extra_log_roots)
    validate_api_tokens_settings()  # fail closed: malformed API_TOKENS must not start in open dev mode
    validate_oidc_settings()  # fail closed: a half-configured SSO setup must not start (and fall open)
    validate_verifier_settings()  # fail closed: misconfigured sandbox must fail startup
    redis_url = get_redis_url()
    if get_worker_mode() == "external" and not redis_url and isinstance(JOB_QUEUE, InMemoryJobQueue):
        raise RuntimeError(
            "VPI_WORKER_MODE=external requires VPI_REDIS_URL to be configured."
        )
    if EVENT_PUBSUB is None and redis_url:
        EVENT_PUBSUB = build_pubsub_from_env()
    if redis_url and isinstance(SESSION_LOCK, InMemorySessionLock):
        SESSION_LOCK = RedisSessionLock(redis_url=redis_url)
    if get_worker_mode() == "external" and redis_url:
        if isinstance(JOB_QUEUE, InMemoryJobQueue):
            JOB_QUEUE = RedisJobQueue(redis_url=redis_url)
    try:
        yield
    finally:
        tasks = [t for t in SESSION_TASKS.values() if not t.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=5.0)
            if pending:
                logger.warning(
                    "Shutdown grace timeout reached with %d running session task(s)",
                    len(pending),
                )
            for task in tasks:
                if task.done() and not task.cancelled():
                    task.exception()
        SESSION_TASKS.clear()
        if _BACKGROUND_FLUSH_TASKS:
            _, flush_pending = await asyncio.wait(list(_BACKGROUND_FLUSH_TASKS), timeout=5.0)
            if flush_pending:
                logger.warning(
                    "Shutdown grace timeout reached with %d pending background flush(es)",
                    len(flush_pending),
                )
        for name, backend_obj in (
            ("event pub/sub", EVENT_PUBSUB),
            ("job queue", JOB_QUEUE),
            ("session lock", SESSION_LOCK),
        ):
            close_fn = getattr(backend_obj, "close", None) if backend_obj is not None else None
            if callable(close_fn):
                try:
                    res = close_fn()
                    if asyncio.iscoroutine(res):
                        await res
                except Exception:  # noqa: BLE001
                    logger.warning("Error closing %s on shutdown", name, exc_info=True)
        try:
            await close_shared_http_client()
        except Exception:  # noqa: BLE001
            logger.warning("Error closing shared HTTP client on shutdown", exc_info=True)
        try:
            close_remote_sandbox_client()
        except Exception:  # noqa: BLE001
            logger.warning("Error closing remote sandbox client on shutdown", exc_info=True)
        try:
            STORE.close()
        except Exception:  # noqa: BLE001
            logger.warning("Error closing persistence store on shutdown", exc_info=True)


# Every /api route requires access (VPI_API_TOKEN, or loopback-only when no token is configured).
api = APIRouter(dependencies=[Depends(require_api_access)])
public_api = APIRouter()
# Credential-guessing limiters fail closed: if the shared Redis counter is unavailable they answer 503
# instead of falling back to per-process counters that an attacker could multiply across replicas.
_LOGIN_LIMITER = SlidingWindowRateLimiter(
    max_events=10, window_seconds=60.0, namespace="auth_login", fail_closed=True
)
_OIDC_LIMITER = SlidingWindowRateLimiter(
    max_events=30, window_seconds=60.0, namespace="auth_oidc", fail_closed=True
)
_LLM_TEST_LIMITER = SlidingWindowRateLimiter(
    max_events=20, window_seconds=60.0, namespace="llm_test", fail_closed=False
)
OIDC_BINDING_COOKIE = "vpi_oidc_bind"
OIDC_BINDING_PATH = "/api/auth/oidc"
LEGACY_TOKEN_COOKIE = "vpi_token"  # nosec B105

try:
    ACTIVE_DOMAIN_PLUGIN: DomainPlugin | None = load_domain_plugin()
except PluginNotFoundError:
    ACTIVE_DOMAIN_PLUGIN = None
STORE = (
    PersistenceStore(domain_plugin=ACTIVE_DOMAIN_PLUGIN)
    if ACTIVE_DOMAIN_PLUGIN is not None
    else PersistenceStore(table_prefix="asc_", seed_defaults=False)
)
_INITIAL_FALLBACK_STORE: PersistenceStore | None = STORE if ACTIVE_DOMAIN_PLUGIN is None else None
SESSIONS: OrderedDict[str, DeliberationSession] = OrderedDict()
SESSION_TASKS: dict[str, asyncio.Task[None]] = {}
SESSION_TASK_OWNERS: dict[str, str] = {}
SESSION_CANCEL_REQUESTED: set[str] = set()
_HYDRATION_LOCKS: weakref.WeakValueDictionary[str, asyncio.Lock] = weakref.WeakValueDictionary()
_BACKGROUND_FLUSH_TASKS: set[asyncio.Task[None]] = set()
JOB_QUEUE: JobQueueBackend = InMemoryJobQueue()
SESSION_LOCK: SessionLockBackend = InMemorySessionLock()
EVENT_PUBSUB: EventPubSub | None = None


async def _lookup_session(raw: str) -> Principal | None:
    """Resolve an opaque session cookie against the *current* store (tests swap `STORE`)."""
    return await asyncio.to_thread(AuthSessionStore(STORE).lookup, raw)


set_session_lookup(_lookup_session)


def set_scale_backends(
    *,
    queue: JobQueueBackend | None = None,
    lock: SessionLockBackend | None = None,
    pubsub: EventPubSub | None = None,
) -> None:
    """Configure queue, distributed lock, and pub/sub backends (used at startup and in tests)."""
    global JOB_QUEUE, SESSION_LOCK, EVENT_PUBSUB
    if queue is not None:
        JOB_QUEUE = queue
    if lock is not None:
        SESSION_LOCK = lock
    EVENT_PUBSUB = pubsub


def _active_default_roster() -> list[AgentProfile]:
    if ACTIVE_DOMAIN_PLUGIN is not None and hasattr(ACTIVE_DOMAIN_PLUGIN, "default_roster"):
        roster = list(ACTIVE_DOMAIN_PLUGIN.default_roster())
        if roster:
            return roster
    return list(DEFAULT_ROSTER)


def get_max_cached_sessions() -> int:
    """Return configured LRU cap for in-memory cached sessions (ASC_MAX_CACHED_SESSIONS / VPI_MAX_CACHED_SESSIONS)."""
    raw = get_env("MAX_CACHED_SESSIONS", "")
    if not raw.strip():
        return DEFAULT_MAX_CACHED_SESSIONS
    try:
        return max(1, int(raw.strip()))
    except ValueError:
        return DEFAULT_MAX_CACHED_SESSIONS


def _has_active_run_task(session_id: str) -> bool:
    task = SESSION_TASKS.get(session_id)
    return task is not None and not task.done()


def _evict_lru_sessions(protected_id: str | None = None) -> None:
    cap = get_max_cached_sessions()
    while len(SESSIONS) > cap:
        evicted = False
        for sid, sess in list(SESSIONS.items()):
            if sid == protected_id:
                continue
            if _has_active_run_task(sid) or sess._lock.locked() or sess.has_subscribers():
                continue
            del SESSIONS[sid]
            evicted = True
            break
        if not evicted:
            break


def _cache_session(session_id: str, session: DeliberationSession) -> None:
    SESSIONS[session_id] = session
    SESSIONS.move_to_end(session_id)
    _evict_lru_sessions(protected_id=session_id)


def set_persistence_store(new_store: PersistenceStore, clear_cache: bool = True) -> None:
    """Swap active PersistenceStore (used for testing restart hydration or custom DSNs)."""
    global STORE
    STORE = new_store
    if clear_cache:
        SESSIONS.clear()
        SESSION_TASKS.clear()
        SESSION_TASK_OWNERS.clear()
        SESSION_CANCEL_REQUESTED.clear()


def _evict_if_finished(session_id: str, session: DeliberationSession) -> None:
    """Drop a finished (completed or failed) session from memory; the store can rehydrate it on demand.

    Skipped while an operation still holds the session lock, when a recoverable non-completed session
    holds non-persisted client API keys, and when the cache holds a different object for this id
    (e.g. after `set_persistence_store`).
    """
    if session.phase != PhaseId.COMPLETED and session._requires_client_api_key:
        return
    finished = session.phase == PhaseId.COMPLETED or session.failure_reason is not None
    if finished and not session._lock.locked() and SESSIONS.get(session_id) is session:
        del SESSIONS[session_id]


def _too_many_runs() -> HTTPException:
    return HTTPException(
        status_code=429,
        detail="Too many active runs; wait for a running session to finish",
        headers={"Retry-After": "30"},
    )


def _check_run_capacity(owner_id: str) -> None:
    """Reject (429) a new in-process auto-run when the per-user or global concurrency cap is reached.

    Synchronous on purpose: callers run it immediately before `_start_run_task`, so no other request
    can slip in between the check and the registration of the new task.
    """
    total = 0
    owned = 0
    for sid, task in SESSION_TASKS.items():
        if task.done():
            continue
        total += 1
        if SESSION_TASK_OWNERS.get(sid) == owner_id:
            owned += 1
    if owned >= get_max_active_runs_per_user() or total >= get_max_active_runs_global():
        logger.warning("Auto-run refused: concurrency cap reached", extra={"owner_id": owner_id})
        raise _too_many_runs()


async def _check_queue_capacity() -> None:
    """External worker mode: bound the job backlog by the global cap (running jobs are bounded by workers)."""
    if await JOB_QUEUE.pending_count() >= get_max_active_runs_global():
        logger.warning("Auto-run refused: job queue is full")
        raise _too_many_runs()


def _start_run_task(
    session_id: str,
    session: DeliberationSession,
    *,
    lock_owner: str | None = None,
    lock_ttl: float = 120.0,
) -> asyncio.Task[None]:
    """Run `session.run_all()` in the background with optional distributed lock renewal and cleanup."""

    async def _run_with_lock() -> None:
        if lock_owner is None:
            await session.run_all()
            return
        lock_lost = False
        inner_task = asyncio.create_task(session.run_all())

        async def _renew_loop() -> None:
            nonlocal lock_lost
            consecutive_errors = 0
            while True:
                await asyncio.sleep(lock_ttl / 3.0)
                try:
                    ok = await SESSION_LOCK.renew(session_id, lock_owner, ttl_seconds=lock_ttl)
                    if not ok:
                        logger.warning(
                            "Inline auto-run session lock renewal returned False; aborting run",
                            extra={"session_id": session_id},
                        )
                        lock_lost = True
                        session._suppress_persistence = True
                        if SESSIONS.get(session_id) is session:
                            SESSIONS.pop(session_id, None)
                        if not inner_task.done():
                            inner_task.cancel()
                        return
                    consecutive_errors = 0
                except Exception:  # noqa: BLE001
                    consecutive_errors += 1
                    logger.warning(
                        "Inline auto-run session lock renewal failed (%d/2)",
                        consecutive_errors,
                        extra={"session_id": session_id},
                        exc_info=True,
                    )
                    if consecutive_errors >= 2:
                        lock_lost = True
                        session._suppress_persistence = True
                        if SESSIONS.get(session_id) is session:
                            SESSIONS.pop(session_id, None)
                        if not inner_task.done():
                            inner_task.cancel()
                        return

        renew_task = asyncio.create_task(_renew_loop())
        try:
            await inner_task
        except asyncio.CancelledError:
            if not inner_task.done():
                inner_task.cancel()
                try:
                    await inner_task
                except asyncio.CancelledError:
                    pass
            if lock_lost:
                return
            raise
        finally:
            renew_task.cancel()
            try:
                await renew_task
            except asyncio.CancelledError:
                pass
            if lock_lost:
                if SESSIONS.get(session_id) is session:
                    SESSIONS.pop(session_id, None)
            else:
                try:
                    await SESSION_LOCK.release(session_id, lock_owner)
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "Inline auto-run session lock release failed",
                        extra={"session_id": session_id},
                        exc_info=True,
                    )

    task = asyncio.create_task(_run_with_lock())
    SESSION_TASKS[session_id] = task
    SESSION_TASK_OWNERS[session_id] = session.owner_id
    task.add_done_callback(lambda t: _on_run_task_done(session_id, session, t))
    return task


def _on_run_task_done(session_id: str, session: DeliberationSession, task: asyncio.Task[None]) -> None:
    if SESSION_TASKS.get(session_id) is task:
        del SESSION_TASKS[session_id]
        SESSION_TASK_OWNERS.pop(session_id, None)
    if task.cancelled():
        if session_id in SESSION_CANCEL_REQUESTED:
            SESSION_CANCEL_REQUESTED.discard(session_id)
            if session.phase != PhaseId.COMPLETED and session.failure_reason is None:
                try:
                    session.mark_cancelled("Cancelled by Seminar Chair", flush=False)
                    if session.store is not None and not session._suppress_persistence:
                        flush_task = asyncio.create_task(session._flush_persistence())
                        _BACKGROUND_FLUSH_TASKS.add(flush_task)

                        def _after_cancel_flush(t: asyncio.Task[None]) -> None:
                            _BACKGROUND_FLUSH_TASKS.discard(t)
                            if not t.cancelled() and t.exception() is not None:
                                logger.error(
                                    "Background cancellation flush failed",
                                    extra={"session_id": session_id},
                                    exc_info=t.exception(),
                                )
                            _evict_if_finished(session_id, session)

                        flush_task.add_done_callback(_after_cancel_flush)
                        return
                except Exception:  # noqa: BLE001 - never raise inside a done callback
                    logger.error(
                        "Could not record deferred session cancellation",
                        extra={"session_id": session_id},
                        exc_info=True,
                    )
            _evict_if_finished(session_id, session)
        return
    exc = task.exception()
    if exc is not None:
        # Full detail stays in the server log; the client-visible event carries a generic reason.
        logger.error("Session run failed", extra={"session_id": session_id}, exc_info=exc)
        try:
            if isinstance(exc, SafetyGateBlockedError):
                # Safety gate already recorded safety_blocked=True and emitted safety_gate_blocked;
                # never call mark_failed() or compile an incomplete report.
                session.report = None
            else:
                if isinstance(exc, SandboxUnavailableError):
                    reason = "Verification sandbox unavailable; resume this session when it is restored."
                elif isinstance(exc, PhaseExecutionError):
                    reason = str(exc)
                else:
                    reason = "An internal error stopped this session. See server logs."
                session.mark_failed(reason, flush=False)
            if session.store is not None and not session._suppress_persistence:
                flush_task = asyncio.create_task(session._flush_persistence())
                _BACKGROUND_FLUSH_TASKS.add(flush_task)

                def _after_flush(t: asyncio.Task[None]) -> None:
                    _BACKGROUND_FLUSH_TASKS.discard(t)
                    if not t.cancelled() and t.exception() is not None:
                        logger.error(
                            "Background failure flush failed",
                            extra={"session_id": session_id},
                            exc_info=t.exception(),
                        )
                    _evict_if_finished(session_id, session)

                flush_task.add_done_callback(_after_flush)
                return
        except Exception:  # noqa: BLE001 - never let reporting raise inside a callback
            logger.error(
                "Could not record session failure", extra={"session_id": session_id}, exc_info=True
            )
    _evict_if_finished(session_id, session)


def _require_admin(principal: Principal) -> None:
    """Reject non-admin principals with HTTP 403."""
    if not principal.is_admin:
        raise HTTPException(status_code=403, detail="Admin privileges required")


def _get_or_restore_session(
    session_id: str, principal: Principal | None = None
) -> DeliberationSession:
    """Fetch active session from memory, or rehydrate from store, enforcing ownership."""
    session = SESSIONS.get(session_id)
    if session is not None:
        SESSIONS.move_to_end(session_id)
        if principal is not None:
            assert_session_access(principal, session.owner_id)
        return session

    publisher = EVENT_PUBSUB.publish_sync if EVENT_PUBSUB is not None else None
    restored = DeliberationSession.restore_from_store(
        session_id=session_id,
        store=STORE,
        event_publisher=publisher,
        domain_plugin=ACTIVE_DOMAIN_PLUGIN,
    )
    if restored is None:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    if principal is not None:
        assert_session_access(principal, restored.owner_id)
    _cache_session(session_id, restored)
    return restored


def _is_distributed_mode() -> bool:
    """True when external workers or cross-replica pub/sub can mutate sessions outside this process."""
    return get_worker_mode() == "external" or EVENT_PUBSUB is not None


def _preserve_client_api_keys(
    source: DeliberationSession | None,
    target: DeliberationSession,
) -> None:
    """Re-apply non-persisted in-memory client API keys when rehydrating an active session."""
    if (
        source is None
        or not getattr(source, "_requires_client_api_key", False)
        or target.phase == PhaseId.COMPLETED
    ):
        return
    if source.llm_config.api_key and not target.llm_config.api_key:
        target.llm_config.api_key = source.llm_config.api_key
    if source.llm.default_config.api_key and not target.llm.default_config.api_key:
        target.llm.default_config.api_key = source.llm.default_config.api_key
    for aid, src_cfg in source.llm.agent_configs.items():
        dst_cfg = target.llm.agent_configs.get(aid)
        if dst_cfg is not None and src_cfg.api_key and not dst_cfg.api_key:
            dst_cfg.api_key = src_cfg.api_key


async def _get_or_restore_session_async(
    session_id: str,
    principal: Principal | None = None,
    *,
    fresh: bool = False,
) -> DeliberationSession:
    """Async variant of `_get_or_restore_session` with singleflight hydration and distributed-mode freshness."""
    bypass_cache = fresh or (_is_distributed_mode() and not _has_active_run_task(session_id))
    if not bypass_cache:
        session = SESSIONS.get(session_id)
        if session is not None:
            SESSIONS.move_to_end(session_id)
            if principal is not None:
                assert_session_access(principal, session.owner_id)
            return session

    lock = _HYDRATION_LOCKS.get(session_id)
    if lock is None:
        lock = asyncio.Lock()
        _HYDRATION_LOCKS[session_id] = lock
    async with lock:
        existing = SESSIONS.get(session_id)
        if existing is not None and (
            not bypass_cache or existing._lock.locked() or _has_active_run_task(session_id)
        ):
            SESSIONS.move_to_end(session_id)
            if principal is not None:
                assert_session_access(principal, existing.owner_id)
            return existing
        publisher = EVENT_PUBSUB.publish_sync if EVENT_PUBSUB is not None else None
        restored = await asyncio.to_thread(
            DeliberationSession.restore_from_store,
            session_id=session_id,
            store=STORE,
            event_publisher=publisher,
            domain_plugin=ACTIVE_DOMAIN_PLUGIN,
        )
        if restored is None:
            raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
        if principal is not None:
            assert_session_access(principal, restored.owner_id)
        existing_after = SESSIONS.get(session_id)
        if existing_after is not None and (
            existing_after._lock.locked() or _has_active_run_task(session_id)
        ):
            return existing_after
        _preserve_client_api_keys(existing_after or existing, restored)
        _cache_session(session_id, restored)
        return restored


@asynccontextmanager
async def _session_mutation_lock(session_id: str) -> AsyncIterator[None]:
    """Ensure no active run task or distributed worker lock is held before mutating a session."""
    if _has_active_run_task(session_id):
        raise HTTPException(
            status_code=409,
            detail=(
                "Session is actively auto-running; cancel or wait for completion "
                "before mutating session state."
            ),
        )
    owner = f"api-{uuid.uuid4().hex}"
    ttl = 120.0
    acquired = await SESSION_LOCK.acquire(session_id, owner, ttl_seconds=ttl)
    if not acquired:
        raise HTTPException(
            status_code=409,
            detail=(
                "Session is locked by another operation or worker; "
                "cancel or wait for completion before retrying."
            ),
        )
    if _has_active_run_task(session_id):
        try:
            await SESSION_LOCK.release(session_id, owner)
        except Exception:  # noqa: BLE001
            logger.warning(
                "API session mutation lock release failed after race check",
                extra={"session_id": session_id},
                exc_info=True,
            )
        raise HTTPException(
            status_code=409,
            detail=(
                "Session is actively auto-running; cancel or wait for completion "
                "before mutating session state."
            ),
        )

    caller_task = asyncio.current_task()
    lock_lost = False

    def _abort_on_lock_loss() -> None:
        nonlocal lock_lost
        lock_lost = True
        sess = SESSIONS.get(session_id)
        if sess is not None:
            sess._suppress_persistence = True
            SESSIONS.pop(session_id, None)
        if caller_task is not None and not caller_task.done():
            caller_task.cancel()

    async def _renew_loop() -> None:
        consecutive_errors = 0
        while True:
            await asyncio.sleep(ttl / 3.0)
            try:
                ok = await SESSION_LOCK.renew(session_id, owner, ttl_seconds=ttl)
                if not ok:
                    logger.warning(
                        "API session mutation lock renewal returned False; aborting mutation",
                        extra={"session_id": session_id},
                    )
                    _abort_on_lock_loss()
                    return
                consecutive_errors = 0
            except Exception:  # noqa: BLE001
                consecutive_errors += 1
                logger.warning(
                    "API session mutation lock renewal failed (%d/2)",
                    consecutive_errors,
                    extra={"session_id": session_id},
                    exc_info=True,
                )
                if consecutive_errors >= 2:
                    _abort_on_lock_loss()
                    return

    renew_task = asyncio.create_task(_renew_loop())
    try:
        yield
    except asyncio.CancelledError:
        if lock_lost:
            raise HTTPException(
                status_code=409,
                detail="Session mutation lock lost during operation; retry after confirming session state.",
            ) from None
        raise
    finally:
        renew_task.cancel()
        try:
            await renew_task
        except asyncio.CancelledError:
            pass
        if lock_lost:
            cached = SESSIONS.get(session_id)
            if cached is not None and cached._suppress_persistence:
                SESSIONS.pop(session_id, None)
        else:
            try:
                await SESSION_LOCK.release(session_id, owner)
            except Exception:  # noqa: BLE001
                logger.warning(
                    "API session mutation lock release failed",
                    extra={"session_id": session_id},
                    exc_info=True,
                )


def _snapshot_for_principal(session: DeliberationSession, principal: Principal) -> dict[str, Any]:
    """Return a session snapshot with storage details redacted for non-admin callers."""
    snap = session.snapshot()
    snap["is_running"] = bool(
        (_has_active_run_task(session.session_id) or session._lock.locked())
        and session.phase != PhaseId.COMPLETED
        and not session.failure_reason
        and not session.safety_blocked
    )
    snap["storage"] = _safe_storage_summary(principal)
    if session.safety_blocked:
        snap["proposals"] = []
        snap["critiques"] = []
        snap["report"] = None
        snap["mcts_tree"] = {"nodes": {}, "root_id": None, "active_node_id": None}
    return snap


def _missing_server_credentials(
    agent_configs: dict[str, Any],
    *,
    ignore_client_keys: bool = True,
    include_openai_compatible: bool = False,
) -> list[str]:
    """Return sorted server API key env vars missing for live providers in `agent_configs`."""
    env_map = {
        "gemini": "GEMINI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "openai": "OPENAI_API_KEY",
        "deepseek": "DEEPSEEK_API_KEY",
    }
    if include_openai_compatible:
        env_map["openai_compatible"] = "OPENAI_COMPATIBLE_API_KEY"
    return sorted(
        {
            env_var
            for cfg in agent_configs.values()
            if (env_var := env_map.get(cfg.provider))
            and (ignore_client_keys or not getattr(cfg, "api_key", ""))
            and not (os.environ.get(env_var) and server_key_allowed_for(cfg.base_url))
        }
    )


class LoginRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)


@public_api.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@public_api.get("/readyz")
async def readyz() -> JSONResponse:
    """Unauthenticated readiness probe: status only (details live behind admin auth)."""
    db_ok = await asyncio.to_thread(STORE.ping)
    return JSONResponse(
        status_code=200 if db_ok else 503, content={"status": "ok" if db_ok else "degraded"}
    )


@api.get("/api/admin/readiness")
async def readiness_details(principal: CurrentPrincipal) -> JSONResponse:
    """Admin-only readiness detail: storage location (credentials redacted) and prover inventory."""
    _require_admin(principal)
    db_ok = await asyncio.to_thread(STORE.ping)
    mode = get_verifier_mode()
    break_glass = bool(get_env("ALLOW_UNSAFE_SUBPROCESS_VERIFIER", "").strip() == "1")
    sandbox_ok = await asyncio.to_thread(check_remote_sandbox_health) if mode == "remote" else None
    provers = await asyncio.to_thread(detect_prover_toolchains)

    payload: dict[str, Any] = {
        "status": "ok" if db_ok else "degraded",
        "storage": {**STORE.describe(), "ok": db_ok},
        "provers": provers,
        "verifier_mode": mode,
        "break_glass_active": break_glass,
    }
    if sandbox_ok is not None:
        payload["sandbox_ok"] = sandbox_ok

    return JSONResponse(status_code=200 if db_ok else 503, content=payload)


def _safe_storage_summary(principal: Principal | None) -> dict[str, Any]:
    """Return full storage diagnostics for admins, and redacted backend-only info for non-admins."""
    desc = STORE.describe()
    if principal is not None and principal.is_admin:
        return desc
    return {"backend": desc.get("backend", "sqlite")}


@api.get("/metrics")
async def get_metrics(principal: CurrentPrincipal) -> Response:
    _require_admin(principal)
    if not metrics_enabled():
        raise HTTPException(status_code=404, detail="Metrics disabled")
    set_active_sessions(len(SESSIONS))
    payload, content_type = render_metrics()
    return Response(content=payload, media_type=content_type)


def _set_session_cookie(response: Response, raw: str, expires: datetime, request: Request) -> None:
    max_age = max(1, int((expires - datetime.now(UTC)).total_seconds()))
    response.set_cookie(
        SESSION_COOKIE_NAME,
        raw,
        httponly=True,
        samesite="strict",
        secure=cookie_secure_flag(effective_request_scheme(request)),
        max_age=max_age,
        path="/",
    )
    response.delete_cookie(LEGACY_TOKEN_COOKIE, path="/")


@public_api.get("/api/auth/status")
async def auth_status(request: Request) -> dict[str, Any]:
    required = auth_is_configured()
    principal = await resolve_session_principal(request)
    payload: dict[str, Any] = {
        "auth_required": required,
        "authenticated": (not required) or (principal is not None),
    }
    if principal is not None:
        payload["user_id"] = principal.user_id
        payload["role"] = principal.role
    if oidc_enabled():
        payload["oidc_login_url"] = "/api/auth/oidc/login"
    return payload


async def _limit_login(request: Request) -> None:
    await _LOGIN_LIMITER.check_async(extract_client_ip(request))


@public_api.post("/api/auth/login", dependencies=[Depends(_limit_login)])
async def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    """Exchange a service token for an opaque session cookie (the token itself is never stored)."""
    if oidc_enabled():
        raise HTTPException(status_code=403, detail="Token login is disabled; sign in with SSO")
    principal = authenticate_token(req.token)
    if principal is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    raw, expires = await asyncio.to_thread(AuthSessionStore(STORE).create_session, principal, "token")
    _set_session_cookie(response, raw, expires, request)
    return {"ok": True}


@public_api.get("/api/auth/oidc/login")
async def oidc_login(
    request: Request, next_path: Annotated[str, Query(alias="next", max_length=512)] = "/"
) -> RedirectResponse:
    """Start the Authorization Code + PKCE flow: persist state/nonce/verifier, redirect to the IdP."""
    if not oidc_enabled():
        raise HTTPException(status_code=404, detail="SSO is not enabled")
    await _OIDC_LIMITER.check_async(extract_client_ip(request))
    try:
        client = get_oidc_client()
        nonce = secrets.token_urlsafe(32)
        verifier, challenge = new_pkce_pair()
        binding = secrets.token_urlsafe(32)
        auth_store = AuthSessionStore(STORE)
        state = await asyncio.to_thread(
            auth_store.create_login_state,
            nonce=nonce,
            code_verifier=verifier,
            binding=binding,
            next_path=safe_next_path(next_path),
        )
        url = await client.build_authorization_url(state=state, nonce=nonce, code_challenge=challenge)
    except (OIDCConfigError, OIDCError, httpx.HTTPError, ValueError):
        logger.error("OIDC login could not be started", exc_info=True)
        raise HTTPException(status_code=503, detail="Single sign-on is currently unavailable") from None
    await asyncio.to_thread(auth_store.prune_expired)
    redirect = RedirectResponse(url, status_code=302)
    redirect.set_cookie(
        OIDC_BINDING_COOKIE,
        binding,
        httponly=True,
        samesite="lax",  # must accompany the top-level redirect back from the IdP
        secure=cookie_secure_flag(effective_request_scheme(request)),
        max_age=600,
        path=OIDC_BINDING_PATH,
    )
    return redirect


@public_api.get("/api/auth/oidc/callback")
async def oidc_callback(
    request: Request,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    state: Annotated[str | None, Query(max_length=256)] = None,
    error: Annotated[str | None, Query(max_length=128)] = None,
) -> RedirectResponse:
    """Finish the flow: verify state + browser binding, redeem the code, validate the ID token, log in."""
    if not oidc_enabled():
        raise HTTPException(status_code=404, detail="SSO is not enabled")
    await _OIDC_LIMITER.check_async(extract_client_ip(request))

    def _failed(reason: str) -> RedirectResponse:
        redirect = RedirectResponse(f"/?login_error={reason}", status_code=302)
        redirect.delete_cookie(OIDC_BINDING_COOKIE, path=OIDC_BINDING_PATH)
        return redirect

    if error or not code or not state:
        logger.warning("OIDC callback without a code", extra={"idp_error": (error or "")[:64]})
        return _failed("failed")
    auth_store = AuthSessionStore(STORE)
    login = await asyncio.to_thread(auth_store.consume_login_state, state)
    binding = request.cookies.get(OIDC_BINDING_COOKIE, "")
    if login is None or not binding or not hmac.compare_digest(hash_secret(binding), login.binding_hash):
        logger.warning("OIDC callback with unknown, expired or foreign state")
        return _failed("failed")
    try:
        client = get_oidc_client()
        id_token = await client.exchange_code(code, login.code_verifier)
        claims = await client.validate_id_token(id_token, login.nonce)
        principal = principal_from_claims(client.config, claims)
    except OIDCAccessDeniedError:
        logger.info("OIDC login denied by group policy")
        return _failed("denied")
    except (OIDCConfigError, OIDCError, httpx.HTTPError, ValueError):
        logger.warning("OIDC login failed", exc_info=True)
        return _failed("failed")
    raw, expires = await asyncio.to_thread(auth_store.create_session, principal, "oidc")
    redirect = RedirectResponse(login.next_path, status_code=302)
    _set_session_cookie(redirect, raw, expires, request)
    redirect.delete_cookie(OIDC_BINDING_COOKIE, path=OIDC_BINDING_PATH)
    logger.info("OIDC login succeeded", extra={"user_id": principal.user_id, "role": principal.role})
    return redirect


@public_api.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response) -> dict[str, Any]:
    """Revoke the server-side session (effective immediately) and clear the cookies."""
    raw = request.cookies.get(SESSION_COOKIE_NAME, "")
    if raw:
        enforce_same_origin_for_cookie_auth(request)
        await asyncio.to_thread(AuthSessionStore(STORE).revoke, raw)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    response.delete_cookie(LEGACY_TOKEN_COOKIE, path="/")
    return {"ok": True}


@api.get("/api/researchers")
async def list_researchers(
    principal: CurrentPrincipal,
    include_inactive: bool = False,
) -> dict[str, Any]:
    researchers = (
        await asyncio.to_thread(STORE.list_researchers, include_inactive=include_inactive)
        if STORE
        else _active_default_roster()
    )
    return {"researchers": [r.model_dump() for r in researchers]}


@api.post("/api/researchers")
async def create_or_update_researcher(
    req: CreateResearcherRequest,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    _require_admin(principal)
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    prof = AgentProfile(
        agent_id=req.agent_id,
        name=req.name,
        role_title=req.role_title,
        specialty=req.specialty,
        home_zone=req.home_zone,
        role=req.role,
        is_scholar=req.is_scholar or req.role in {"scholar", "repair_scholar"},
        avatar_color=req.avatar_color,
        initials=req.initials,
        is_default=False,
        is_active=True,
    )
    saved = await asyncio.to_thread(STORE.upsert_researcher, prof)
    return {"ok": True, "researcher": saved.model_dump()}


@api.delete("/api/researchers/{agent_id}")
async def delete_researcher(
    agent_id: str,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    _require_admin(principal)
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    active = await asyncio.to_thread(STORE.list_researchers, include_inactive=False)
    if any(r.agent_id == agent_id for r in active):
        reason = missing_required_roles(r for r in active if r.agent_id != agent_id)
        if reason is not None:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot deactivate researcher: {reason}",
            )
    ok = await asyncio.to_thread(STORE.soft_delete_researcher, agent_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Active researcher '{agent_id}' not found")
    return {"ok": True, "agent_id": agent_id, "deleted": True}


@api.post("/api/researchers/restore-defaults")
async def restore_default_researchers(
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    _require_admin(principal)
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    restored = await asyncio.to_thread(STORE.restore_default_roster)
    return {"ok": True, "researchers": [r.model_dump() for r in restored]}


@api.get("/api/projects")
async def list_projects(principal: CurrentPrincipal) -> dict[str, Any]:
    projects = await asyncio.to_thread(STORE.list_projects) if STORE else []
    return {"projects": [p.model_dump() for p in projects]}


@api.post("/api/projects")
async def create_project(
    req: CreateProjectRequest,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    _require_admin(principal)
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    created = await asyncio.to_thread(
        STORE.create_project,
        title=req.title,
        core_question=req.core_question,
        boundary_conditions=req.boundary_conditions,
        symmetries=req.symmetries,
        known_constraints=req.known_constraints,
        search_mode=req.search_mode,
    )
    return {"ok": True, "project": created.model_dump()}


@api.patch("/api/projects/{project_id}")
async def update_project(
    project_id: Annotated[str, FastAPIPath(pattern=PROJECT_ID_PATTERN)],
    req: UpdateProjectRequest,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    _require_admin(principal)
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    updated = await asyncio.to_thread(
        STORE.update_project_search_mode,
        project_id,
        req.search_mode,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return {"ok": True, "project": updated.model_dump()}


@api.delete("/api/projects/{project_id}")
async def delete_project(
    project_id: Annotated[str, FastAPIPath(pattern=PROJECT_ID_PATTERN)],
    principal: CurrentPrincipal,
    cascade: bool = Query(default=False),
) -> dict[str, Any]:
    _require_admin(principal)
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    project = await asyncio.to_thread(STORE.get_project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.is_default:
        raise HTTPException(
            status_code=400, detail="Default seeded projects cannot be deleted."
        )
    sids = await asyncio.to_thread(STORE.list_project_session_ids, project_id)
    for sid in sids:
        if (
            _has_active_run_task(sid)
            or (sid in SESSIONS and SESSIONS[sid]._lock.locked())
            or await SESSION_LOCK.is_locked(sid)
        ):
            raise HTTPException(
                status_code=409,
                detail="Cannot delete project while a session in this project is actively running. Cancel the run first.",
            )
    outcome = await asyncio.to_thread(STORE.delete_project, project_id, cascade=cascade)
    status = outcome.get("status")
    if status == "not_found":
        raise HTTPException(status_code=404, detail="Project not found")
    if status == "default_protected":
        raise HTTPException(
            status_code=400, detail="Default seeded projects cannot be deleted."
        )
    if status == "legacy_non_empty":
        raise HTTPException(
            status_code=400,
            detail="Unassigned Sessions still contains sessions or references; enable cascade delete to remove them.",
        )

    affected_sids = outcome.get("session_ids") or []
    for sid in affected_sids:
        if cascade:
            SESSIONS.pop(sid, None)
        elif sid in SESSIONS:
            SESSIONS[sid].project_id = "legacy"

    projects = await asyncio.to_thread(STORE.list_projects)
    return {
        "ok": True,
        "project_id": project_id,
        "deleted": True,
        "cascade": cascade,
        "deleted_sessions": int(outcome.get("deleted_sessions", 0)),
        "deleted_references": int(outcome.get("deleted_references", 0)),
        "reassigned_sessions": int(outcome.get("reassigned_sessions", 0)),
        "reassigned_references": int(outcome.get("reassigned_references", 0)),
        "projects": [p.model_dump() for p in projects],
    }


@api.get("/api/projects/{project_id}/references")
async def list_project_references(
    project_id: Annotated[str, FastAPIPath(pattern=PROJECT_ID_PATTERN)],
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    project = await asyncio.to_thread(STORE.get_project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    refs = await asyncio.to_thread(STORE.list_project_references, project_id)
    return {"references": [p.model_dump() for p in refs]}


@api.post("/api/projects/{project_id}/references")
async def add_project_reference(
    project_id: Annotated[str, FastAPIPath(pattern=PROJECT_ID_PATTERN)],
    req: AddReferenceRequest,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    _require_admin(principal)
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    project = await asyncio.to_thread(STORE.get_project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        paper = await resolve_paper_from_url(req.url)
    except PaperResolutionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if req.key_constraint:
        paper = paper.model_copy(update={"key_constraint": req.key_constraint})
    saved = await asyncio.to_thread(STORE.upsert_project_reference, project_id, paper)
    extract_hook = (
        getattr(ACTIVE_DOMAIN_PLUGIN, "extract_reference_source", None)
        if ACTIVE_DOMAIN_PLUGIN is not None
        else None
    )
    if callable(extract_hook):
        try:
            extraction = await extract_hook(saved)
            if extraction is not None:
                await asyncio.to_thread(STORE.save_reference_extraction, extraction)
        except Exception as exc:  # noqa: BLE001
            logger.info(
                "Skipping domain source extraction for %s (%s): %s",
                saved.arxiv_id or saved.url,
                saved.reference_id,
                exc,
            )
    if req.session_id:
        try:
            await _get_or_restore_session_async(req.session_id, principal=principal)
            async with _session_mutation_lock(req.session_id):
                session = await _get_or_restore_session_async(
                    req.session_id, principal=principal, fresh=_is_distributed_mode()
                )
                if not session.project_id or session.project_id == project_id:
                    session.add_reference_paper(saved, flush=False)
                    await session._flush_persistence()
        except HTTPException:
            pass
    refs = await asyncio.to_thread(STORE.list_project_references, project_id)
    return {"ok": True, "paper": saved.model_dump(), "references": [p.model_dump() for p in refs]}


@api.delete("/api/projects/{project_id}/references/{reference_id}")
async def delete_project_reference(
    project_id: Annotated[str, FastAPIPath(pattern=PROJECT_ID_PATTERN)],
    reference_id: Annotated[str, FastAPIPath(pattern=r"^[a-f0-9]{10,32}$")],
    principal: CurrentPrincipal,
    session_id: Annotated[str | None, Query(pattern=_SESSION_ID_RE)] = None,
) -> dict[str, Any]:
    _require_admin(principal)
    if not STORE:
        raise HTTPException(status_code=503, detail="Persistence store not available")
    existing_refs = await asyncio.to_thread(STORE.list_project_references, project_id)
    target = next((r for r in existing_refs if r.reference_id == reference_id), None)
    deleted = await asyncio.to_thread(STORE.delete_project_reference, project_id, reference_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Reference not found")
    if session_id:
        try:
            await _get_or_restore_session_async(session_id, principal=principal)
            async with _session_mutation_lock(session_id):
                session = await _get_or_restore_session_async(
                    session_id, principal=principal, fresh=_is_distributed_mode()
                )
                session.remove_paper(
                    reference_id=reference_id,
                    arxiv_id=target.arxiv_id if target else "",
                    url=target.url if target else "",
                    flush=False,
                )
                await session._flush_persistence()
        except HTTPException:
            pass
    refs = await asyncio.to_thread(STORE.list_project_references, project_id)
    return {
        "ok": True,
        "reference_id": reference_id,
        "deleted": True,
        "references": [p.model_dump() for p in refs],
    }


@api.delete("/api/sessions/{session_id}/papers")
async def delete_session_paper(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
    arxiv_id: Annotated[str, Query(max_length=128)] = "",
    url: Annotated[str, Query(max_length=2048)] = "",
) -> dict[str, Any]:
    if not arxiv_id.strip() and not url.strip():
        raise HTTPException(status_code=422, detail="Provide arxiv_id or url to remove a paper")
    await _get_or_restore_session_async(session_id, principal=principal)
    async with _session_mutation_lock(session_id):
        session = await _get_or_restore_session_async(
            session_id, principal=principal, fresh=_is_distributed_mode()
        )
        removed = session.remove_paper(
            arxiv_id=arxiv_id.strip(),
            url=url.strip(),
            flush=False,
        )
        if not removed:
            raise HTTPException(status_code=404, detail="Paper not found in session")
        await session._flush_persistence()
        return {
            "ok": True,
            "deleted": True,
            "papers": [p.model_dump() for p in session.papers],
        }


@api.get("/api/presets")
async def get_presets(principal: CurrentPrincipal) -> dict[str, Any]:
    active_roster = (
        await asyncio.to_thread(STORE.list_researchers, include_inactive=False)
        if STORE
        else _active_default_roster()
    )
    scenarios_list = (
        list(ACTIVE_DOMAIN_PLUGIN.preset_scenarios().values())
        if ACTIVE_DOMAIN_PLUGIN is not None
        else []
    )
    return {
        "scenarios": scenarios_list,
        "roster": [a.model_dump() for a in active_roster],
        "budget_tiers": [
            {
                "label": "Quick Smoke Test (B = 5 / agent · 30 total)",
                "budget_per_agent": 5,
                "max_generations": 2,
            },
            {
                "label": "Deep Seminar — Default (B = 25 / agent · 150 total)",
                "budget_per_agent": 25,
                "max_generations": 2,
            },
            {
                "label": "Frontier MCTS Tree Search (B = 100 / agent · 600 total)",
                "budget_per_agent": 100,
                "max_generations": 3,
            },
            {
                "label": "Overnight MCTS Exploration (B = 200 / agent · 1,200 total)",
                "budget_per_agent": 200,
                "max_generations": 4,
            },
        ],
        "env_providers": {
            "gemini_env_set": bool(os.environ.get("GEMINI_API_KEY")),
            "anthropic_env_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "openai_env_set": bool(os.environ.get("OPENAI_API_KEY")),
            "deepseek_env_set": bool(os.environ.get("DEEPSEEK_API_KEY")),
            "openai_compatible_env_set": bool(os.environ.get("OPENAI_COMPATIBLE_BASE_URL")),
        },
        "decorrelation_presets": {
            key: {
                "label": spec["label"],
                "description": spec["description"],
                "assignments": {
                    aid: cfg.redacted_summary()
                    for aid, cfg in spec["assignments"].items()
                },
            }
            for key, spec in DECORRELATION_PRESET_SPECS.items()
        },
        "provers": await asyncio.to_thread(detect_prover_toolchains),
        "storage": _safe_storage_summary(principal),
    }


@api.get("/api/provers")
async def get_provers() -> dict[str, Any]:
    provers = await asyncio.to_thread(detect_prover_toolchains)
    return {"provers": provers}


@api.post("/api/llm/test")
async def test_llm_endpoint(
    req: TestLLMConnectionRequest,
    request: Request,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    """Pre-flight connectivity probe for the configured default LLM or active team matrix."""
    await _LLM_TEST_LIMITER.check_async(extract_client_ip(request))
    if req.test_team:
        roster = (
            await asyncio.to_thread(STORE.list_researchers, include_inactive=False)
            if STORE
            else _active_default_roster()
        )
        if not roster:
            roster = _active_default_roster()
        resolved = resolve_agent_llm_configs(
            default_config=req.llm_config,
            decorrelation_preset=req.decorrelation_preset,
            agent_overrides=req.agent_llm_overrides,
            agent_ids=[a.agent_id for a in roster],
            agent_roles={a.agent_id: a.role for a in roster},
        )
        grouped: dict[tuple[str, str, str, str, str], tuple[Any, list[str]]] = {}
        for aid, cfg in resolved.items():
            key = (
                cfg.provider,
                cfg.effective_model(),
                cfg.base_url,
                cfg.reasoning_effort,
                cfg.api_key,
            )
            if key not in grouped:
                grouped[key] = (cfg, [aid])
            else:
                grouped[key][1].append(aid)
        entries = list(grouped.values())
        probed = await asyncio.gather(*(test_llm_connection(cfg) for cfg, _ in entries))
        results = [
            {**res, "agent_ids": aids}
            for res, (_, aids) in zip(probed, entries, strict=True)
        ]
    else:
        results = [await test_llm_connection(req.llm_config)]
    return {"ok": all(r["ok"] for r in results), "results": results}


@api.get("/api/storage")
async def get_storage(principal: CurrentPrincipal) -> dict[str, Any]:
    owner_filter = None if principal.is_admin else principal.user_id
    saved_count = await asyncio.to_thread(
        STORE.count_sessions, owner_id=owner_filter
    )
    return {
        "storage": _safe_storage_summary(principal),
        "saved_sessions_count": saved_count,
    }


@api.get("/api/sessions")
async def list_persisted_sessions(
    principal: CurrentPrincipal,
    limit: int = Query(default=30, ge=1, le=200),
    project_id: str | None = Query(default=None, pattern=PROJECT_ID_PATTERN),
) -> dict[str, Any]:
    owner_filter = None if principal.is_admin else principal.user_id
    sessions = await asyncio.to_thread(
        STORE.list_sessions, limit=limit, owner_id=owner_filter, project_id=project_id
    )
    return {
        "storage": _safe_storage_summary(principal),
        "sessions": sessions,
    }


@api.post("/api/sessions", dependencies=[Depends(limit_session_creation)])
async def create_session(
    req: CreateSessionRequest,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    project = (
        await asyncio.to_thread(STORE.get_project, req.project_id)
        if req.project_id
        else None
    )
    if req.project_id and project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    active_roster = None
    if project is not None and project.requires_live_llm:
        active_roster = (
            await asyncio.to_thread(STORE.list_researchers, include_inactive=False)
            if STORE
            else _active_default_roster()
        )
        active_agent_ids = {a.agent_id for a in active_roster}
        has_live_override = any(
            agent_id in active_agent_ids and cfg.provider != "benchmark"
            for agent_id, cfg in (req.agent_llm_overrides or {}).items()
        )
        if (
            req.llm_config.provider == "benchmark"
            and req.decorrelation_preset == "uniform"
            and not has_live_override
        ):
            raise HTTPException(
                status_code=400,
                detail=(
                    "This project is a live-LLM benchmark with no bundled simulated solution. "
                    "Select a live LLM provider instead of 'benchmark'."
                ),
            )
    if req.auto_run:
        # Fail fast, before a session is built and persisted. The inline path re-checks right
        # before starting the task, because building the session yields to other requests.
        if get_worker_mode() == "external":
            if active_roster is None:
                active_roster = (
                    await asyncio.to_thread(STORE.list_researchers, include_inactive=False)
                    if STORE
                    else _active_default_roster()
                )
            preview_configs = resolve_agent_llm_configs(
                req.llm_config,
                req.decorrelation_preset,
                req.agent_llm_overrides,
                agent_ids=[a.agent_id for a in active_roster],
                agent_roles={a.agent_id: a.role for a in active_roster},
            )
            client_supplied_key = bool(
                req.llm_config.api_key
                or any(c.api_key for c in (req.agent_llm_overrides or {}).values())
            )
            missing = _missing_server_credentials(
                preview_configs,
                include_openai_compatible=client_supplied_key,
            )
            if missing:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        "Cannot enqueue auto-run in external worker mode: client-supplied API keys "
                        "are not persisted and server credentials are missing "
                        f"({', '.join(missing)})."
                    ),
                )
            await _check_queue_capacity()
        else:
            _check_run_capacity(principal.user_id)
    publisher = EVENT_PUBSUB.publish_sync if EVENT_PUBSUB is not None else None
    parsed_constraint_spec = None
    if req.constraint_spec is not None:
        validate_spec_fn = (
            getattr(ACTIVE_DOMAIN_PLUGIN, "validate_constraint_spec", None)
            if ACTIVE_DOMAIN_PLUGIN is not None
            else None
        )
        if callable(validate_spec_fn):
            try:
                parsed_constraint_spec = validate_spec_fn(req.constraint_spec)
            except (ValidationError, ValueError, UnsafeVerificationCodeError) as exc:
                raise HTTPException(
                    status_code=422,
                    detail=f"Invalid constraint_spec: {exc}",
                ) from exc
            parsed_constraint_spec.approved_by_user = True
    session = await asyncio.to_thread(
        DeliberationSession,
        problem=req.problem,
        scenario_key=req.scenario_key,
        budget_per_agent=req.budget_per_agent,
        max_generations=req.max_generations,
        search_mode=req.search_mode,
        mcts_rollouts=req.mcts_rollouts,
        beam_width=req.beam_width,
        max_scratchpad_turns=req.max_scratchpad_turns,
        budget_policy=req.budget_policy,
        enable_phase0_spec=req.enable_phase0_spec,
        constraint_spec=parsed_constraint_spec,
        enable_triangulation=req.enable_triangulation,
        derivation_mode=req.derivation_mode,
        skip_ste100=req.skip_ste100,
        exploration_c=req.exploration_c,
        llm_config=req.llm_config,
        decorrelation_preset=req.decorrelation_preset,
        agent_llm_overrides=req.agent_llm_overrides,
        store=STORE,
        max_usd_budget=effective_usd_budget(req.max_usd_budget),
        owner_id=principal.user_id,
        project_id=req.project_id,
        event_publisher=publisher,
        domain_plugin=ACTIVE_DOMAIN_PLUGIN,
    )
    _cache_session(session.session_id, session)

    if req.auto_run:
        if get_worker_mode() == "external":
            await _check_queue_capacity()
            await JOB_QUEUE.clear_cancelled(session.session_id)
            await JOB_QUEUE.enqueue(
                DeliberationJob.create(session.session_id, owner_id=principal.user_id)
            )
        else:
            run_owner = f"run-{uuid.uuid4().hex}"
            acquired = await SESSION_LOCK.acquire(session.session_id, run_owner, ttl_seconds=120.0)
            if not acquired:
                raise HTTPException(
                    status_code=409,
                    detail="Session is locked by another operation or worker; retry shortly.",
                )
            try:
                _check_run_capacity(principal.user_id)
                _start_run_task(session.session_id, session, lock_owner=run_owner, lock_ttl=120.0)
            except Exception:
                try:
                    await SESSION_LOCK.release(session.session_id, run_owner)
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "Failed to release inline auto-run lock after startup error",
                        extra={"session_id": session.session_id},
                        exc_info=True,
                    )
                raise

    return _snapshot_for_principal(session, principal)


@api.get("/api/sessions/{session_id}")
async def get_session(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    session = await _get_or_restore_session_async(session_id, principal)
    return _snapshot_for_principal(session, principal)


def _safety_blocked_response(
    *,
    reason: str,
    rule_id: str = "",
    phase: str = "",
) -> JSONResponse:
    return JSONResponse(
        status_code=403,
        content={
            "detail": reason or "Session blocked by domain safety policy gate.",
            "error_code": "safety_blocked",
            "rule_id": rule_id,
            "phase": phase,
        },
    )


@api.post("/api/sessions/{session_id}/advance")
async def advance_session(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
) -> Any:
    await _get_or_restore_session_async(session_id, principal)
    async with _session_mutation_lock(session_id):
        session = await _get_or_restore_session_async(session_id, principal, fresh=_is_distributed_mode())
        try:
            await session.advance_one_phase()
        except SafetyGateBlockedError as exc:
            await session._flush_persistence()
            return _safety_blocked_response(
                reason=exc.reason, rule_id=exc.rule_id, phase=exc.phase
            )
        except SandboxUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Verification sandbox unavailable; resume when restored",
            ) from exc
        except PhaseExecutionError as exc:
            session.mark_failed(str(exc), flush=False)
            await session._flush_persistence()
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        snapshot = _snapshot_for_principal(session, principal)
        _evict_if_finished(session_id, session)
        return snapshot


@api.post("/api/sessions/{session_id}/cancel")
async def cancel_session(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    session = await _get_or_restore_session_async(session_id, principal)
    task = SESSION_TASKS.get(session_id)
    was_running = False
    still_stopping = False
    if task is not None and not task.done():
        was_running = True
        task.cancel()
        _, pending = await asyncio.wait({task}, timeout=5.0)
        if pending:
            still_stopping = True
            SESSION_CANCEL_REQUESTED.add(session_id)
            logger.warning("Cancel timed out waiting for task", extra={"session_id": session_id})
        else:
            if SESSION_TASKS.get(session_id) is task:
                SESSION_TASKS.pop(session_id, None)
                SESSION_TASK_OWNERS.pop(session_id, None)
            if not task.cancelled():
                exc = task.exception()
                if exc is not None:
                    logger.warning(
                        "Cancelled session task raised on exit",
                        extra={"session_id": session_id},
                        exc_info=exc,
                    )
    elif task is not None and task.done():
        SESSION_TASKS.pop(session_id, None)
        SESSION_TASK_OWNERS.pop(session_id, None)

    locked = await SESSION_LOCK.is_locked(session_id)
    if get_worker_mode() == "external" or locked:
        await JOB_QUEUE.mark_cancelled(session_id)
        if locked:
            was_running = True
    if session.phase != PhaseId.COMPLETED and not locked and not still_stopping:
        try:
            async with _session_mutation_lock(session_id):
                session = await _get_or_restore_session_async(
                    session_id, principal, fresh=_is_distributed_mode()
                )
                if session.phase != PhaseId.COMPLETED:
                    session.mark_cancelled("Cancelled by Seminar Chair", flush=False)
                    await session._flush_persistence()
        except HTTPException as exc:
            if exc.status_code == 409:
                await JOB_QUEUE.mark_cancelled(session_id)
                was_running = True
            else:
                raise
    snapshot = _snapshot_for_principal(session, principal)
    if not still_stopping:
        _evict_if_finished(session_id, session)
    return {
        "cancelled": True,
        "was_running": was_running,
        "still_stopping": still_stopping,
        "session": snapshot,
    }


@api.post("/api/sessions/{session_id}/resume")
async def resume_persisted_session(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
    auto_run: bool = False,
) -> Any:
    """Rehydrate a persisted session after a server restart and optionally resume continuous execution."""
    session = await _get_or_restore_session_async(session_id, principal)
    if session.safety_blocked and auto_run:
        return _safety_blocked_response(
            reason=session.safety_block_reason
            or "Cannot resume session blocked by safety policy gate.",
            rule_id=session.safety_block_rule_id,
            phase=session.phase.value,
        )
    if session.phase != PhaseId.COMPLETED and (
        session._requires_client_api_key or get_worker_mode() == "external"
    ):
        missing = _missing_server_credentials(
            session.llm.agent_configs,
            ignore_client_keys=(get_worker_mode() == "external"),
            include_openai_compatible=session._requires_client_api_key,
        )
        if missing and (session._requires_client_api_key or (auto_run and get_worker_mode() == "external")):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Cannot resume live session after restart: client-supplied API keys are not "
                    f"persisted and server credentials are missing ({', '.join(missing)})."
                ),
            )
    if auto_run and session.phase != PhaseId.COMPLETED:
        if get_worker_mode() == "external":
            if not await SESSION_LOCK.is_locked(session_id):
                await _check_queue_capacity()
                should_enqueue = False
                async with _session_mutation_lock(session_id):
                    session = await _get_or_restore_session_async(
                        session_id, principal, fresh=_is_distributed_mode()
                    )
                    if session.safety_blocked:
                        return _safety_blocked_response(
                            reason=session.safety_block_reason
                            or "Cannot resume session blocked by safety policy gate.",
                            rule_id=session.safety_block_rule_id,
                            phase=session.phase.value,
                        )
                    if session.phase != PhaseId.COMPLETED:
                        session.failure_reason = None
                        await session._flush_persistence()
                        should_enqueue = True
                if should_enqueue:
                    await JOB_QUEUE.clear_cancelled(session_id)
                    await JOB_QUEUE.enqueue(
                        DeliberationJob.create(session_id, owner_id=principal.user_id)
                    )
        else:
            start_owner = f"resume-{uuid.uuid4().hex}"
            if await SESSION_LOCK.acquire(session_id, start_owner, ttl_seconds=120.0):
                lock_transferred = False
                try:
                    session = await _get_or_restore_session_async(
                        session_id, principal, fresh=_is_distributed_mode()
                    )
                    if session.safety_blocked:
                        return _safety_blocked_response(
                            reason=session.safety_block_reason
                            or "Cannot resume session blocked by safety policy gate.",
                            rule_id=session.safety_block_rule_id,
                            phase=session.phase.value,
                        )
                    existing = SESSION_TASKS.get(session_id)
                    if (
                        (existing is None or existing.done())
                        and not session._lock.locked()
                        and session.phase != PhaseId.COMPLETED
                    ):
                        _check_run_capacity(session.owner_id)
                        session.failure_reason = None
                        _start_run_task(
                            session_id, session, lock_owner=start_owner, lock_ttl=120.0
                        )
                        lock_transferred = True
                finally:
                    if not lock_transferred:
                        try:
                            await SESSION_LOCK.release(session_id, start_owner)
                        except Exception:  # noqa: BLE001
                            logger.warning(
                                "Inline resume lock release failed",
                                extra={"session_id": session_id},
                                exc_info=True,
                            )
    return _snapshot_for_principal(session, principal)


@api.post("/api/sessions/{session_id}/partial-report")
async def compile_partial_report(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
) -> Any:
    """Compile a zero-LLM-cost incomplete report from preserved work without completing the session."""
    await _get_or_restore_session_async(session_id, principal)
    async with _session_mutation_lock(session_id):
        session = await _get_or_restore_session_async(session_id, principal, fresh=_is_distributed_mode())
        if session.safety_blocked:
            return _safety_blocked_response(
                reason=session.safety_block_reason
                or "Partial report suppressed: session blocked by safety policy gate.",
                rule_id=session.safety_block_rule_id,
                phase=session.phase.value,
            )
        if session.phase == PhaseId.COMPLETED or (
            session.report is not None and not session.report.is_incomplete
        ):
            raise HTTPException(
                status_code=409,
                detail="Session already has a completed final report; refusing to overwrite with a partial report.",
            )
        if not session.proposals:
            raise HTTPException(
                status_code=409,
                detail="No proposals have been generated yet; cannot compile a partial report.",
            )
        report = session.compile_incomplete_report(flush=False)
        await session._flush_persistence()
        return {"report": report.model_dump(), "session": _snapshot_for_principal(session, principal)}


@api.get("/api/sessions/{session_id}/tree")
async def get_mcts_tree(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
) -> Any:
    session = await _get_or_restore_session_async(session_id, principal)
    if getattr(session, "safety_blocked", False):
        return _safety_blocked_response(
            reason=session.safety_block_reason
            or "Derivation tree suppressed: session blocked by safety policy gate.",
            rule_id=session.safety_block_rule_id,
            phase=session.phase.value,
        )
    return session.mcts.summary_dict()


@api.post("/api/sessions/{session_id}/mcts-rollout")
async def trigger_mcts_rollouts(
    session_id: SessionIdPath,
    req: MCTSRolloutRequest,
    principal: CurrentPrincipal,
) -> Any:
    await _get_or_restore_session_async(session_id, principal)
    async with _session_mutation_lock(session_id):
        session = await _get_or_restore_session_async(
            session_id, principal, fresh=_is_distributed_mode()
        )
        if session.safety_blocked:
            return _safety_blocked_response(
                reason=session.safety_block_reason
                or "MCTS rollout suppressed: session blocked by safety policy gate.",
                rule_id=session.safety_block_rule_id,
                phase=session.phase.value,
            )
        try:
            nodes = await session.run_extra_mcts_rollouts(count=req.rollouts)
        except SafetyGateBlockedError as exc:
            await session._flush_persistence()
            return _safety_blocked_response(
                reason=exc.reason, rule_id=exc.rule_id, phase=exc.phase
            )
        except SandboxUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Verification sandbox unavailable; resume when restored",
            ) from exc
        except PhaseExecutionError as exc:
            session.mark_failed(str(exc), flush=False)
            await session._flush_persistence()
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except QuotaExhaustedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {
            "created_nodes": [n.model_dump() for n in nodes],
            "mcts_tree": session.mcts.summary_dict(),
            "budgets": session.budget.snapshot(),
        }


@api.post("/api/sessions/{session_id}/fork")
async def fork_checkpoint_branch(
    session_id: SessionIdPath,
    req: ForkBranchRequest,
    principal: CurrentPrincipal,
) -> Any:
    await _get_or_restore_session_async(session_id, principal)
    async with _session_mutation_lock(session_id):
        session = await _get_or_restore_session_async(
            session_id, principal, fresh=_is_distributed_mode()
        )
        if session.safety_blocked:
            return _safety_blocked_response(
                reason=session.safety_block_reason
                or "Checkpoint fork suppressed: session blocked by safety policy gate.",
                rule_id=session.safety_block_rule_id,
                phase=session.phase.value,
            )
        try:
            node = await session.fork_from_checkpoint(
                parent_node_id=req.parent_node_id,
                branch_directive=req.branch_directive,
                author_id=req.author_id,
            )
        except SafetyGateBlockedError as exc:
            await session._flush_persistence()
            return _safety_blocked_response(
                reason=exc.reason, rule_id=exc.rule_id, phase=exc.phase
            )
        except SandboxUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail="Verification sandbox unavailable; resume when restored",
            ) from exc
        except PhaseExecutionError as exc:
            session.mark_failed(str(exc), flush=False)
            await session._flush_persistence()
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except KeyError as exc:
            logger.warning("Fork parent not found", extra={"session_id": session_id, "error": str(exc)})
            raise HTTPException(status_code=404, detail="Parent node not found") from exc
        except QuotaExhaustedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError:
            logger.exception("Fork failed", extra={"session_id": session_id})
            raise HTTPException(status_code=502, detail="Fork failed; see server logs") from None
        return {
            "forked_node": node.model_dump(),
            "mcts_tree": session.mcts.summary_dict(),
            "budgets": session.budget.snapshot(),
        }


@api.post("/api/sessions/{session_id}/directive")
async def post_directive(
    session_id: SessionIdPath,
    req: ChairDirectiveRequest,
    principal: CurrentPrincipal,
) -> Any:
    await _get_or_restore_session_async(session_id, principal)
    async with _session_mutation_lock(session_id):
        session = await _get_or_restore_session_async(session_id, principal, fresh=_is_distributed_mode())
        if session.safety_blocked:
            return _safety_blocked_response(
                reason=session.safety_block_reason
                or "Directive rejected: session blocked by safety policy gate.",
                rule_id=session.safety_block_rule_id,
                phase=session.phase.value,
            )
        try:
            session.evaluate_safety_gate(
                "directive_intake",
                {
                    "directive": req.directive,
                    "domain_id": session.plugin.manifest.domain_id,
                },
            )
        except SafetyGateBlockedError as exc:
            await session._flush_persistence()
            return _safety_blocked_response(
                reason=exc.reason, rule_id=exc.rule_id, phase=exc.phase
            )
        session.add_directive(req.directive, flush=False)
        await session._flush_persistence()
        return {"ok": True, "directives": session.directives}


@api.post("/api/sessions/{session_id}/constraint-spec/approve")
async def approve_session_constraint_spec(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
) -> dict[str, Any]:
    """Approve the Phase 0 Physics Constraint Spec so passing proposals qualify as SPEC_VERIFIED."""
    await _get_or_restore_session_async(session_id, principal)
    async with _session_mutation_lock(session_id):
        session = await _get_or_restore_session_async(session_id, principal, fresh=_is_distributed_mode())
        if session.constraint_spec is None:
            raise HTTPException(
                status_code=404, detail="Session has no Phase 0 constraint spec to approve"
            )
        session.approve_constraint_spec()
        await session._flush_persistence()
        return _snapshot_for_principal(session, principal)


@api.get("/api/sessions/{session_id}/report.md")
async def download_report_markdown(
    session_id: SessionIdPath,
    principal: CurrentPrincipal,
) -> Any:
    session = await _get_or_restore_session_async(session_id, principal)
    if getattr(session, "safety_blocked", False):
        return _safety_blocked_response(
            reason=session.safety_block_reason
            or "Report download suppressed: session blocked by safety policy gate.",
            rule_id=session.safety_block_rule_id,
            phase=session.phase.value,
        )
    if session.report is None:
        raise HTTPException(status_code=409, detail="Final report is not generated yet")
    headers = {
        "Content-Disposition": f'attachment; filename="physics_institute_{session_id}_report.md"'
    }
    return PlainTextResponse(
        content=session.report.to_combined_markdown(),
        media_type="text/markdown; charset=utf-8",
        headers=headers,
    )


def _parse_last_event_id(raw: str | None) -> int:
    """Parse the SSE ``Last-Event-ID`` header; anything invalid means "replay everything"."""
    if raw is None or not raw.isascii() or not raw.isdigit() or len(raw) > 12:
        return 0
    return int(raw)


def _format_sse(ev: Any) -> str:
    return f"id: {ev.seq}\ndata: {json.dumps(ev.model_dump())}\n\n"


@api.get("/api/sessions/{session_id}/events")
async def stream_session_events(
    session_id: SessionIdPath,
    request: Request,
    principal: CurrentPrincipal,
    after_seq: int = Query(default=0, ge=0),
) -> Any:
    session = await _get_or_restore_session_async(session_id, principal)
    if getattr(session, "safety_blocked", False):
        return _safety_blocked_response(
            reason=session.safety_block_reason
            or "Event stream suppressed: session blocked by safety policy gate.",
            rule_id=session.safety_block_rule_id,
            phase=session.phase.value,
        )
    last_event_id = max(_parse_last_event_id(request.headers.get("last-event-id")), after_seq)
    pubsub = EVENT_PUBSUB
    if pubsub is not None:
        try:
            queue = await pubsub.subscribe(session_id)
        except TooManySubscribersError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc

        async def _pubsub_event_generator() -> AsyncIterator[str]:
            sent_seq = last_event_id
            pending_gap_seq: int | None = None
            buffered_events: dict[int, WorldEvent] = {}
            terminal_types = (
                "session_completed",
                "session_failed",
                "session_cancelled",
                "safety_gate_blocked",
            )

            async def _load_db_gap(
                *, wait_for_target: int | None = None, max_wait_s: float = 0.05
            ) -> list[WorldEvent]:
                deadline = asyncio.get_running_loop().time() + max_wait_s
                while True:
                    missed = await asyncio.to_thread(
                        STORE.load_events, session_id, after_seq=sent_seq
                    )
                    if wait_for_target is None or any(m.seq >= wait_for_target for m in missed):
                        return missed
                    now = asyncio.get_running_loop().time()
                    if now >= deadline:
                        return missed
                    await asyncio.sleep(min(0.05, deadline - now))

            def _drain_contiguous_buffered() -> list[WorldEvent]:
                drained: list[WorldEvent] = []
                nonlocal sent_seq
                while (sent_seq + 1) in buffered_events:
                    nxt = buffered_events.pop(sent_seq + 1)
                    sent_seq = nxt.seq
                    drained.append(nxt)
                return drained

            inc_sse_streams()
            try:
                history = await asyncio.to_thread(
                    STORE.load_events, session_id, after_seq=last_event_id
                )
                for past in history:
                    if past.seq <= sent_seq:
                        continue
                    sent_seq = past.seq
                    yield _format_sse(past)

                rec = await asyncio.to_thread(STORE.load_session_record, session_id)
                if rec is not None and (
                    rec["phase"] == PhaseId.COMPLETED.value
                    or rec["state"].get("failure_reason") is not None
                    or rec["state"].get("safety_blocked") is True
                ):
                    final_missed = await asyncio.to_thread(
                        STORE.load_events, session_id, after_seq=sent_seq
                    )
                    for m_ev in final_missed:
                        if m_ev.seq <= sent_seq:
                            continue
                        sent_seq = m_ev.seq
                        yield _format_sse(m_ev)
                    return

                while True:
                    try:
                        ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                        if ev is None:
                            break
                        if ev.seq <= sent_seq:
                            continue
                        if ev.payload.get("truncated"):
                            pending_gap_seq = (
                                ev.seq
                                if pending_gap_seq is None
                                else min(pending_gap_seq, ev.seq)
                            )
                            missed = await _load_db_gap(
                                wait_for_target=pending_gap_seq, max_wait_s=0.05
                            )
                            for m_ev in missed:
                                if m_ev.seq <= sent_seq:
                                    continue
                                sent_seq = m_ev.seq
                                buffered_events.pop(m_ev.seq, None)
                                yield _format_sse(m_ev)
                                if m_ev.event_type in terminal_types:
                                    return
                            if sent_seq >= pending_gap_seq:
                                pending_gap_seq = None
                                for b_ev in _drain_contiguous_buffered():
                                    yield _format_sse(b_ev)
                                    if b_ev.event_type in terminal_types:
                                        return
                            continue
                        if pending_gap_seq is not None or ev.seq > sent_seq + 1:
                            if len(buffered_events) < 512:
                                buffered_events[ev.seq] = ev
                            if pending_gap_seq is None:
                                pending_gap_seq = sent_seq + 1
                            is_terminal = ev.event_type in terminal_types
                            missed = await _load_db_gap(
                                wait_for_target=ev.seq if is_terminal else pending_gap_seq,
                                max_wait_s=2.0 if is_terminal else 0.05,
                            )
                            for m_ev in missed:
                                if m_ev.seq <= sent_seq:
                                    continue
                                sent_seq = m_ev.seq
                                buffered_events.pop(m_ev.seq, None)
                                yield _format_sse(m_ev)
                                if m_ev.event_type in terminal_types:
                                    return
                            if pending_gap_seq is not None and sent_seq >= pending_gap_seq:
                                pending_gap_seq = None
                                for b_ev in _drain_contiguous_buffered():
                                    yield _format_sse(b_ev)
                                    if b_ev.event_type in terminal_types:
                                        return
                            if is_terminal:
                                for b_seq in sorted(buffered_events):
                                    b_ev = buffered_events[b_seq]
                                    if b_ev.seq <= sent_seq:
                                        continue
                                    sent_seq = b_ev.seq
                                    yield _format_sse(b_ev)
                                return
                            continue
                        sent_seq = ev.seq
                        yield _format_sse(ev)
                        if ev.event_type in terminal_types:
                            break
                        for b_ev in _drain_contiguous_buffered():
                            yield _format_sse(b_ev)
                            if b_ev.event_type in terminal_types:
                                return
                    except TimeoutError:
                        if await request.is_disconnected():
                            break
                        if pending_gap_seq is not None:
                            missed = await _load_db_gap(max_wait_s=0.0)
                            for m_ev in missed:
                                if m_ev.seq <= sent_seq:
                                    continue
                                sent_seq = m_ev.seq
                                buffered_events.pop(m_ev.seq, None)
                                yield _format_sse(m_ev)
                                if m_ev.event_type in terminal_types:
                                    return
                            if sent_seq >= pending_gap_seq:
                                pending_gap_seq = None
                                for b_ev in _drain_contiguous_buffered():
                                    yield _format_sse(b_ev)
                                    if b_ev.event_type in terminal_types:
                                        return
                        yield ": keep-alive\n\n"
                        rec = await asyncio.to_thread(STORE.load_session_record, session_id)
                        if rec and (
                            rec["phase"] == PhaseId.COMPLETED.value
                            or rec["state"].get("failure_reason") is not None
                            or rec["state"].get("safety_blocked") is True
                        ):
                            final_missed = await asyncio.to_thread(
                                STORE.load_events, session_id, after_seq=sent_seq
                            )
                            for m_ev in final_missed:
                                if m_ev.seq <= sent_seq:
                                    continue
                                sent_seq = m_ev.seq
                                buffered_events.pop(m_ev.seq, None)
                                yield _format_sse(m_ev)
                            break
            finally:
                dec_sse_streams()
                await pubsub.unsubscribe(session_id, queue)

        return StreamingResponse(
            _pubsub_event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    try:
        queue = session.subscribe()
    except TooManySubscribersError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    async def _event_generator() -> AsyncIterator[str]:
        sent_seq = last_event_id
        inc_sse_streams()
        try:
            for past in list(session.events):
                if past.seq <= sent_seq:
                    continue
                sent_seq = past.seq
                yield _format_sse(past)

            if (
                session.phase == PhaseId.COMPLETED
                or session.failure_reason is not None
                or getattr(session, "safety_blocked", False)
            ):
                for tail in list(session.events):
                    if tail.seq <= sent_seq:
                        continue
                    sent_seq = tail.seq
                    yield _format_sse(tail)
                return

            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15.0)
                    if ev is None:
                        break
                    if ev.seq <= sent_seq:
                        continue
                    sent_seq = ev.seq
                    yield _format_sse(ev)
                    if ev.event_type in (
                        "session_completed",
                        "session_failed",
                        "session_cancelled",
                        "safety_gate_blocked",
                    ):
                        break
                except TimeoutError:
                    if await request.is_disconnected():
                        break
                    yield ": keep-alive\n\n"
                    if (
                        session.phase == PhaseId.COMPLETED
                        or session.failure_reason is not None
                        or getattr(session, "safety_blocked", False)
                    ):
                        for tail in list(session.events):
                            if tail.seq <= sent_seq:
                                continue
                            sent_seq = tail.seq
                            yield _format_sse(tail)
                        break
        finally:
            dec_sse_streams()
            session.unsubscribe(queue)

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@public_api.get("/api/domain/manifest")
async def get_domain_manifest(request: Request) -> dict[str, Any]:
    """Return the active domain plugin's public manifest for frontend configuration."""
    plugin = getattr(request.app.state, "domain_plugin", None) or ACTIVE_DOMAIN_PLUGIN
    if plugin is None:
        raise HTTPException(status_code=503, detail="No active domain plugin configured")
    return dict(plugin.manifest.model_dump())


async def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


def _apply_domain_namespace(plugin: DomainPlugin) -> None:
    """Propagate ``plugin.manifest.namespace_prefix`` across cookies, metrics, pubsub, and worker."""
    global OIDC_BINDING_COOKIE, LEGACY_TOKEN_COOKIE, SESSION_COOKIE_NAME
    manifest = plugin.manifest
    prefix = manifest.namespace_prefix
    configure_cookie_prefix(prefix)
    configure_metrics_prefix(prefix)
    configure_pubsub_prefix(prefix)
    configure_worker_prefix(prefix)
    SESSION_COOKIE_NAME = get_session_cookie_name()
    OIDC_BINDING_COOKIE = manifest.oidc_binding_cookie_name
    LEGACY_TOKEN_COOKIE = manifest.legacy_token_cookie_name


def create_app(
    domain_plugin: DomainPlugin | None = None,
    *,
    store: PersistenceStore | None = None,
) -> FastAPI:
    """Build a configured FastAPI application instance wired to ``domain_plugin``."""
    global ACTIVE_DOMAIN_PLUGIN, _INITIAL_FALLBACK_STORE
    plugin = domain_plugin or load_domain_plugin()
    ACTIVE_DOMAIN_PLUGIN = plugin
    _apply_domain_namespace(plugin)
    if store is not None:
        set_persistence_store(store)
    elif (
        STORE.table_prefix == plugin.manifest.table_prefix
        and STORE._domain_plugin is not None
        and type(STORE._domain_plugin) is type(plugin)
    ):
        STORE._domain_plugin = plugin
        STORE._domain_id = plugin.manifest.domain_id
    elif (
        STORE.table_prefix != plugin.manifest.table_prefix
        or STORE._domain_plugin is not plugin
    ):
        prev_store = STORE
        new_store = PersistenceStore(
            database_url=prev_store.database_url,
            domain_plugin=plugin,
        )
        set_persistence_store(new_store)
        if prev_store is _INITIAL_FALLBACK_STORE:
            prev_store.close()
            _INITIAL_FALLBACK_STORE = None

    enable_docs = docs_enabled()

    @asynccontextmanager
    async def _app_lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        with ExitStack() as resource_stack:
            app_instance.state.resource_stack = resource_stack
            async with lifespan(app_instance):
                yield

    created = FastAPI(
        title=plugin.manifest.display_name or "Agentic Science",
        description=plugin.manifest.description
        or "Multi-agent scientific deliberation and formal verification platform.",
        version="0.2.0",
        lifespan=_app_lifespan,
        docs_url="/docs" if enable_docs else None,
        redoc_url="/redoc" if enable_docs else None,
        openapi_url="/openapi.json" if enable_docs else None,
    )
    created.state.domain_plugin = plugin
    created.state.store = STORE
    created.add_middleware(BodySizeLimitMiddleware)
    created.add_middleware(SecurityHeadersMiddleware)
    created.add_middleware(RequestCorrelationMiddleware)
    created.add_middleware(TrustedHostGuardMiddleware)
    created.include_router(public_api)
    created.include_router(api)
    if hasattr(plugin, "extra_routers"):
        extra = plugin.extra_routers(
            get_store=lambda: STORE,
            require_admin=_require_admin,
            require_api_access=require_api_access,
        )
        for router in extra or []:
            created.include_router(router)
    if hasattr(plugin, "static_dir"):
        domain_static = plugin.static_dir()
        if domain_static is not None and Path(domain_static).is_dir():
            created.mount(
                "/static/domain",
                StaticFiles(directory=str(domain_static)),
                name="domain_static",
            )
    if STATIC_DIR.exists():
        created.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    created.add_api_route("/", serve_index, methods=["GET"])
    return created


app: FastAPI | None = create_app(ACTIVE_DOMAIN_PLUGIN) if ACTIVE_DOMAIN_PLUGIN is not None else None
