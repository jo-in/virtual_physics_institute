"""Structured JSON/text logging, secret redaction, and request/session correlation."""

from __future__ import annotations

import json
import logging
import re
import sys
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .env import get_env

request_id_var: ContextVar[str | None] = ContextVar("vpi_request_id", default=None)
session_id_var: ContextVar[str | None] = ContextVar("vpi_session_id", default=None)

_VALID_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SENSITIVE_EXTRA_KEYS = ("api_key", "token", "secret", "password", "authorization")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._\-+/=]+", re.IGNORECASE)
_BASIC_RE = re.compile(r"(Basic\s+)[A-Za-z0-9+/=]{8,}", re.IGNORECASE)
_SK_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{6,}")
_AIZA_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}")
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")
_DSN_CRED_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^:/@\s]+:)[^@\s/]+(@)")
_JSON_SECRET_RE = re.compile(
    r"""(["'][A-Za-z0-9_-]*(?:api_key|token|secret|password|authorization)["']\s*:\s*["'])[^"']+(["'])""",
    re.IGNORECASE,
)
_HEADER_SECRET_RE = re.compile(
    r"""(["']?(?:x-api-key|x-goog-api-key|x-sandbox-token)["']?\s*[:=]\s*["']?)[^\s"',}]+""",
    re.IGNORECASE,
)
_COOKIE_SECRET_RE = re.compile(
    r"\b([a-z][a-z0-9_]{0,15}_(?:session|oidc_bind|token)=)[^\s;\"']+",
    re.IGNORECASE,
)
_KV_SECRET_RE = re.compile(
    r"((?:api_key|key|token|secret|password)=)[^\s&\"']+", re.IGNORECASE
)

_STANDARD_RECORD_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", (), None).__dict__.keys()) | {
    "message",
    "asctime",
    "taskName",
}


def get_request_id() -> str | None:
    return request_id_var.get()


def get_session_id() -> str | None:
    return session_id_var.get()


@contextmanager
def bind_request_id(request_id: str) -> Iterator[None]:
    tok = request_id_var.set(request_id)
    try:
        yield
    finally:
        request_id_var.reset(tok)


@contextmanager
def bind_session_id(session_id: str) -> Iterator[None]:
    tok = session_id_var.set(session_id)
    try:
        yield
    finally:
        session_id_var.reset(tok)


def redact_text(text: str) -> str:
    """Scrub API keys, Bearer/Basic/JWT tokens, DSN passwords, JSON/header/cookie secrets, and query-param secrets."""
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", text)
    cleaned = _BASIC_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _SK_KEY_RE.sub("sk-[REDACTED]", cleaned)
    cleaned = _AIZA_KEY_RE.sub("AIza[REDACTED]", cleaned)
    cleaned = _JWT_RE.sub("[REDACTED_JWT]", cleaned)
    cleaned = _DSN_CRED_RE.sub(r"\1[REDACTED]\2", cleaned)
    cleaned = _JSON_SECRET_RE.sub(r"\1[REDACTED]\2", cleaned)
    cleaned = _HEADER_SECRET_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _COOKIE_SECRET_RE.sub(r"\1[REDACTED]", cleaned)
    return _KV_SECRET_RE.sub(r"\1[REDACTED]", cleaned)


class _RedactingFilter(logging.Filter):
    """Filter scrubbing secrets from record messages, args, and extras before propagation/formatting."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
        except Exception:  # noqa: BLE001
            if isinstance(record.msg, str):
                record.msg = redact_text(record.msg)
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_text(arg) if isinstance(arg, str) else arg for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: (redact_text(v) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
        else:
            record.msg = redact_text(formatted)
            record.args = None
        for key in list(record.__dict__.keys()):
            if key in _STANDARD_RECORD_ATTRS:
                continue
            if any(marker in key.lower() for marker in _SENSITIVE_EXTRA_KEYS):
                record.__dict__[key] = "[REDACTED]"
            elif isinstance(record.__dict__[key], str):
                record.__dict__[key] = redact_text(record.__dict__[key])
        return True


def _extract_safe_extras(record: logging.LogRecord) -> dict[str, Any]:
    extras: dict[str, Any] = {}
    for k, v in record.__dict__.items():
        if k in _STANDARD_RECORD_ATTRS or k in {"request_id", "session_id"}:
            continue
        if any(marker in k.lower() for marker in _SENSITIVE_EXTRA_KEYS):
            continue
        if isinstance(v, str):
            extras[k] = redact_text(v)
        elif isinstance(v, (int, float, bool)) or v is None:
            extras[k] = v
        else:
            extras[k] = redact_text(str(v))
    return extras


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON log formatter enriched with correlation IDs and redacted fields."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=UTC).isoformat()
        payload: dict[str, Any] = {
            "timestamp": ts,
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
            "request_id": getattr(record, "request_id", None) or request_id_var.get(),
            "session_id": getattr(record, "session_id", None) or session_id_var.get(),
        }
        payload.update(_extract_safe_extras(record))
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, default=str)


def _escape_log_newlines(text: str) -> str:
    """Escape CR/LF so untrusted values cannot forge fake lines in plain-text logs."""
    return text.replace("\r", "\\r").replace("\n", "\\n")


class TextLogFormatter(logging.Formatter):
    """Human-readable log formatter carrying correlation context and redacted secrets."""

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")
        req_id = getattr(record, "request_id", None) or request_id_var.get()
        sess_id = getattr(record, "session_id", None) or session_id_var.get()
        ctx_parts: list[str] = []
        if req_id:
            ctx_parts.append(f"req={_escape_log_newlines(str(req_id))}")
        if sess_id:
            ctx_parts.append(f"sess={_escape_log_newlines(str(sess_id))}")
        ctx = f" [{' '.join(ctx_parts)}]" if ctx_parts else ""
        extras = _extract_safe_extras(record)
        extra_str = ""
        if extras:
            extra_str = " | " + " ".join(
                f"{_escape_log_newlines(str(k))}={_escape_log_newlines(str(v))}"
                for k, v in extras.items()
            )
        msg = _escape_log_newlines(redact_text(record.getMessage()))
        line = f"[{ts}] {record.levelname} {record.name}{ctx}: {msg}{extra_str}"
        if record.exc_info:
            line += "\n" + redact_text(self.formatException(record.exc_info)).replace("\r", "\\r")
        return line


def _resolved_log_format() -> str:
    raw = get_env("LOG_FORMAT", "").strip().lower()
    if raw in {"json", "text"}:
        return raw
    if get_env("ENV", "").strip().lower() == "production":
        return "json"
    return "text"


def _resolved_log_level() -> int:
    raw = get_env("LOG_LEVEL", "INFO").strip().upper()
    level = getattr(logging, raw, None)
    return level if isinstance(level, int) else logging.INFO


_WORKSPACE_LOGGER_ROOTS: tuple[str, ...] = (
    "backend",
    "agentic_science_core",
    "agentic_science_sandbox",
    "sandbox_service",
)


def _attach_redacting_filter(target: logging.Logger | logging.Handler) -> None:
    if not any(isinstance(f, _RedactingFilter) for f in target.filters):
        target.addFilter(_RedactingFilter())


def configure_logging(
    *,
    force: bool = False,
    extra_roots: Iterable[str] = (),
) -> logging.Logger:
    """Configure workspace logger hierarchies with redaction and duplicate-log prevention."""
    level = _resolved_log_level()
    propagate = "pytest" in sys.modules
    fmt = _resolved_log_format()
    formatter: logging.Formatter = JsonLogFormatter() if fmt == "json" else TextLogFormatter()

    # Defense-in-depth: attach redaction to root logger, any existing root handlers, and
    # logging.lastResort so unhandled WARNING/ERROR records cannot leak secrets.
    root_logger = logging.getLogger()
    _attach_redacting_filter(root_logger)
    for root_handler in root_logger.handlers:
        _attach_redacting_filter(root_handler)
    if isinstance(logging.lastResort, logging.Handler):
        _attach_redacting_filter(logging.lastResort)

    logger_roots: list[str] = list(_WORKSPACE_LOGGER_ROOTS)
    for extra in extra_roots:
        cleaned = str(extra).strip()
        if cleaned and cleaned not in logger_roots:
            logger_roots.append(cleaned)

    primary_logger: logging.Logger | None = None
    for logger_name in logger_roots:
        pkg_logger = logging.getLogger(logger_name)
        pkg_logger.setLevel(level)
        # Keep propagation enabled under pytest so caplog captures records; disable outside pytest to
        # avoid duplicate unredacted lines when uvicorn/root handlers are also attached.
        pkg_logger.propagate = propagate
        _attach_redacting_filter(pkg_logger)

        if primary_logger is None:
            primary_logger = pkg_logger

        if pkg_logger.handlers and not force:
            for existing_handler in pkg_logger.handlers:
                _attach_redacting_filter(existing_handler)
            continue

        if force:
            for existing in list(pkg_logger.handlers):
                pkg_logger.removeHandler(existing)

        handler = logging.StreamHandler()
        handler.addFilter(_RedactingFilter())
        handler.setFormatter(formatter)
        pkg_logger.addHandler(handler)

    return primary_logger or logging.getLogger("backend")


class RequestCorrelationMiddleware:
    """Pure ASGI middleware (safe for SSE streams) binding `X-Request-ID` per request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        req_headers = Headers(scope=scope)
        incoming = (req_headers.get("x-request-id") or "").strip()
        req_id = incoming if _VALID_REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex[:16]

        async def send_with_request_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = req_id
            await send(message)

        with bind_request_id(req_id):
            await self.app(scope, receive, send_with_request_id)
