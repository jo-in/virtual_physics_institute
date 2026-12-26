"""Starlette-based verification sandbox HTTP service (vpi-sandbox)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import random
import shutil
import signal
import socket
import ssl
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from .env import get_env, pop_env
from .models import ProverCheckResult
from .registry import SandboxVerifierRegistry, get_default_registry
from .sandbox import (
    _bwrap_is_usable,
    mark_sandbox_server_process,
    register_secret_mount_dir,
)

logger = logging.getLogger("sandbox_service")

MAX_BODY_BYTES = 192 * 1024  # 192 KiB
MAX_CODE_CHARS = 40_000

_AUTH_TOKEN: bytes | None = None
_ACTIVE_REQUESTS = 0
_ACTIVE_NATIVE_REQUESTS = 0
_CONCURRENCY_LOCK = threading.Lock()
_TOTAL_REQUESTS = 0
_MAX_REQUESTS_THRESHOLD = 0
_DRAINING = False


def _parse_int_env(name: str, default: int, *, minimum: int = 0) -> int:
    raw = get_env(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        logger.warning("Invalid %s=%r; using default %d", name, raw, default)
        return default


def _apply_prctl_dumpable() -> None:
    """Disable ptrace / proc dumpable on Linux so child processes cannot inspect memory/env."""
    if sys.platform.startswith("linux"):
        try:
            import ctypes

            libc = ctypes.CDLL("libc.so.6")
            PR_SET_DUMPABLE = 4
            libc.prctl.argtypes = [
                ctypes.c_int,
                ctypes.c_ulong,
                ctypes.c_ulong,
                ctypes.c_ulong,
                ctypes.c_ulong,
            ]
            libc.prctl.restype = ctypes.c_int
            rc = libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)
            if rc != 0:
                logger.warning("prctl(PR_SET_DUMPABLE, 0) returned non-zero status: %d", rc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("prctl(PR_SET_DUMPABLE, 0) failed: %s", exc)


def _init_security_and_auth(registry: SandboxVerifierRegistry | None = None) -> None:
    """Initialize security sandbox flags and read/scrub token from environment."""
    global _AUTH_TOKEN, _MAX_REQUESTS_THRESHOLD

    reg = registry or get_default_registry()
    mark_sandbox_server_process(True)
    os.environ.pop("ASC_VERIFIER_MODE", None)
    os.environ["VPI_VERIFIER_MODE"] = "subprocess"
    _apply_prctl_dumpable()

    is_prod = get_env("ENV", "").strip().lower() == "production"

    token_str = pop_env("SANDBOX_AUTH_TOKEN", "").strip()
    token_file = pop_env("SANDBOX_AUTH_TOKEN_FILE", "").strip()
    unlink_token_file = pop_env("SANDBOX_UNLINK_TOKEN_FILE", "").strip() == "1"
    if token_file:
        register_secret_mount_dir(Path(token_file).parent)

    if not token_str and token_file:
        p = Path(token_file)
        if not p.is_file():
            raise RuntimeError(
                f"VPI_SANDBOX_AUTH_TOKEN_FILE={token_file!r} does not exist or is not a file."
            )
        try:
            token_str = p.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise RuntimeError(
                f"Failed to read VPI_SANDBOX_AUTH_TOKEN_FILE={token_file!r}: {exc}"
            ) from exc
        if not token_str:
            raise RuntimeError(
                f"VPI_SANDBOX_AUTH_TOKEN_FILE={token_file!r} is empty."
            )
        if unlink_token_file:
            try:
                p.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("Could not unlink VPI_SANDBOX_AUTH_TOKEN_FILE %s: %s", token_file, exc)

    if token_str:
        _AUTH_TOKEN = token_str.encode("utf-8")
    else:
        _AUTH_TOKEN = None

    tls_key_candidates = [
        p
        for p in (
            get_env("SANDBOX_TLS_KEY_FILE", "").strip(),
            "/var/run/vpi/sandbox-tls/tls.key",
        )
        if p
    ]
    readable_secret_files = [
        p for p in ([token_file] if token_file else []) + tls_key_candidates if Path(p).is_file()
    ]
    if readable_secret_files:
        tcs = reg.detect_toolchains()
        native_present = [
            name
            for name in reg.native_verifier_names()
            if isinstance(tcs.get(name), dict) and tcs[name].get("native")
        ]
        if native_present:
            bwrap_bin = shutil.which("bwrap")
            bwrap_ok = bool(bwrap_bin and _bwrap_is_usable(bwrap_bin))
            if is_prod and not bwrap_ok:
                raise RuntimeError(
                    f"Refusing to start in production with native prover(s) {', '.join(native_present)} "
                    f"while secret file(s) {', '.join(readable_secret_files)} remain readable on disk "
                    "without usable bubblewrap (bwrap) mount isolation. Stage the auth token in writable "
                    "tmpfs with VPI_SANDBOX_UNLINK_TOKEN_FILE=1 and terminate TLS outside the native prover container."
                )
            logger.warning(
                "Native prover(s) %s detected while secret file(s) %s remain readable on disk; "
                "isolate native provers in a separate UID/mount namespace or stage the token in tmpfs "
                "with VPI_SANDBOX_UNLINK_TOKEN_FILE=1.",
                ", ".join(native_present),
                ", ".join(readable_secret_files),
            )

    if is_prod and not _AUTH_TOKEN:
        raise RuntimeError(
            "VPI_SANDBOX_AUTH_TOKEN or VPI_SANDBOX_AUTH_TOKEN_FILE is required when VPI_ENV=production."
        )

    tls_cert = get_env("SANDBOX_TLS_CERT_FILE", "").strip()
    tls_key = get_env("SANDBOX_TLS_KEY_FILE", "").strip()
    if tls_key:
        register_secret_mount_dir(Path(tls_key).parent)
    tls_ca = get_env("SANDBOX_TLS_CLIENT_CA_FILE", "").strip()
    allow_insecure = get_env("ALLOW_INSECURE_VERIFIER_URL", "").strip() == "1"

    if bool(tls_cert) != bool(tls_key):
        raise RuntimeError(
            "Both VPI_SANDBOX_TLS_CERT_FILE and VPI_SANDBOX_TLS_KEY_FILE must be set together."
        )
    if tls_ca and not (tls_cert and tls_key):
        raise RuntimeError(
            "VPI_SANDBOX_TLS_CLIENT_CA_FILE requires VPI_SANDBOX_TLS_CERT_FILE and VPI_SANDBOX_TLS_KEY_FILE."
        )

    if is_prod and not (tls_cert and tls_key) and not allow_insecure:
        raise RuntimeError(
            "TLS is required for sandbox service in production unless VPI_ALLOW_INSECURE_VERIFIER_URL=1."
        )

    max_reqs = _parse_int_env("VPI_SANDBOX_MAX_REQUESTS", 0, minimum=0)
    if max_reqs > 0:
        # +/- 10% jitter
        _MAX_REQUESTS_THRESHOLD = max(1, int(max_reqs * random.uniform(0.9, 1.1)))  # nosec B311
    else:
        _MAX_REQUESTS_THRESHOLD = 0


class VerifyRequestBody(BaseModel):
    prover: str = Field(min_length=1, max_length=64)
    code: str = Field(max_length=MAX_CODE_CHARS)
    timeout_seconds: float = Field(default=15.0, ge=1.0, le=180.0)
    require_assertion: bool = False

    @field_validator("code")
    @classmethod
    def _validate_utf8_code(cls, value: str) -> str:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("code must be valid UTF-8 (no lone surrogates)") from exc
        return value


def _scrub_auth_token_from_result(result: ProverCheckResult) -> ProverCheckResult:
    """Defense-in-depth: fail and scrub if the sandbox auth token ever appears in prover output."""
    if _AUTH_TOKEN is None or len(_AUTH_TOKEN) < 8:
        return result
    secret = _AUTH_TOKEN.decode("utf-8", errors="ignore")
    if not secret:
        return result
    if secret in (result.stdout or "") or secret in (result.stderr or ""):
        logger.error("Sandbox security violation: auth token detected in prover output; scrubbing response")
        return result.model_copy(
            update={
                "status": "FAILED",
                "stdout": "",
                "stderr": "Sandbox security violation: secret material detected in prover output.",
            }
        )
    return result


async def livez_endpoint(_request: Request) -> Response:
    """Unauthenticated liveness probe: stays 200 during graceful drain so K8s won't kill in-flight work."""
    return JSONResponse({"status": "alive"}, status_code=200)


async def readyz_endpoint(_request: Request) -> Response:
    """Unauthenticated readiness probe: flips to 503 immediately while draining."""
    if _DRAINING:
        return JSONResponse({"status": "draining"}, status_code=503)
    return JSONResponse({"status": "ok"}, status_code=200)


async def healthz_endpoint(_request: Request) -> Response:
    """Unauthenticated health probe endpoint (backward-compatible readiness alias)."""
    return await readyz_endpoint(_request)


def _check_auth(request: Request) -> bool:
    if _AUTH_TOKEN is None:
        return True
    header_val = request.headers.get("X-Sandbox-Token", "").encode("utf-8", errors="replace")
    return hmac.compare_digest(_AUTH_TOKEN, header_val)


def _resolve_request_registry(request: Request) -> SandboxVerifierRegistry:
    reg = getattr(request.app.state, "verifier_registry", None)
    if isinstance(reg, SandboxVerifierRegistry):
        return reg
    return get_default_registry()


async def toolchains_endpoint(request: Request) -> Response:
    """Toolchain inventory endpoint."""
    if not _check_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)

    reg = _resolve_request_registry(request)
    tcs = await asyncio.to_thread(reg.detect_toolchains)
    clean_tcs = {}
    for name, spec in tcs.items():
        entry = dict(spec)
        entry.pop("executable", None)
        entry["isolation"] = "remote-container"
        clean_tcs[name] = entry
    return JSONResponse({"toolchains": clean_tcs})


async def verify_endpoint(request: Request) -> Response:
    """Execute isolated verification request."""
    global _ACTIVE_REQUESTS, _ACTIVE_NATIVE_REQUESTS, _TOTAL_REQUESTS, _DRAINING

    if _DRAINING:
        return JSONResponse(
            {"error": "Service is draining"}, status_code=503, headers={"Retry-After": "1"}
        )

    if not _check_auth(request):
        return JSONResponse({"error": "Unauthorized"}, status_code=401)

    # Check content length
    cl = request.headers.get("content-length")
    if cl:
        try:
            if int(cl) > MAX_BODY_BYTES:
                return JSONResponse({"error": "Payload too large"}, status_code=413)
        except ValueError:
            pass

    # Read streamed body up to cap
    body_chunks = bytearray()
    async for chunk in request.stream():
        body_chunks.extend(chunk)
        if len(body_chunks) > MAX_BODY_BYTES:
            return JSONResponse({"error": "Payload too large"}, status_code=413)

    try:
        body_data = json.loads(body_chunks.decode("utf-8"))
        req = VerifyRequestBody.model_validate(body_data)
    except Exception as exc:
        return JSONResponse({"error": f"Invalid verification request: {exc}"}, status_code=400)

    reg = _resolve_request_registry(request)
    prover_name = req.prover.strip().lower()
    handler = reg.get_handler(prover_name)
    if handler is None or prover_name not in reg.registered_names():
        return JSONResponse({"error": f"Unsupported prover: {req.prover}"}, status_code=400)

    max_concurrent = _parse_int_env("VPI_SANDBOX_MAX_CONCURRENT", 4, minimum=1)
    max_concurrent_native = _parse_int_env("VPI_SANDBOX_MAX_CONCURRENT_NATIVE", 1, minimum=1)

    is_native = reg.is_native_request(prover_name, req.code)
    req_id = uuid.uuid4().hex[:8]
    code_sha = hashlib.sha256(req.code.encode("utf-8", errors="replace")).hexdigest()[:16]
    started = time.perf_counter()

    # Atomic counter check (native requests also count against total concurrency cap)
    with _CONCURRENCY_LOCK:
        if _ACTIVE_REQUESTS >= max_concurrent:
            return JSONResponse(
                {"error": "Sandbox saturated"},
                status_code=503,
                headers={"Retry-After": "1"},
            )
        if is_native and _ACTIVE_NATIVE_REQUESTS >= max_concurrent_native:
            return JSONResponse(
                {"error": "Sandbox saturated (native)"},
                status_code=503,
                headers={"Retry-After": "1"},
            )
        _ACTIVE_REQUESTS += 1
        if is_native:
            _ACTIVE_NATIVE_REQUESTS += 1
        _TOTAL_REQUESTS += 1

    slot_released = False
    worker_entered = False

    def _release_slot_locked() -> None:
        global _ACTIVE_REQUESTS, _ACTIVE_NATIVE_REQUESTS
        nonlocal slot_released
        if slot_released:
            return
        slot_released = True
        _ACTIVE_REQUESTS = max(0, _ACTIVE_REQUESTS - 1)
        if is_native:
            _ACTIVE_NATIVE_REQUESTS = max(0, _ACTIVE_NATIVE_REQUESTS - 1)

    def _release_slot() -> None:
        with _CONCURRENCY_LOCK:
            _release_slot_locked()

    def _run_in_worker() -> ProverCheckResult | None:
        nonlocal worker_entered
        with _CONCURRENCY_LOCK:
            if slot_released:
                return None
            worker_entered = True
        try:
            return handler(
                req.code,
                timeout_seconds=req.timeout_seconds,
                require_assertion=req.require_assertion,
            )
        finally:
            _release_slot()

    try:
        try:
            result = await asyncio.to_thread(_run_in_worker)
        except BaseException:
            with _CONCURRENCY_LOCK:
                if not worker_entered and not slot_released:
                    _release_slot_locked()
            raise
        if result is None:
            return JSONResponse({"error": f"Unsupported prover: {req.prover}"}, status_code=400)

        result = _scrub_auth_token_from_result(result)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        logger.info(
            "Verify completed",
            extra={
                "request_id": req_id,
                "prover": req.prover,
                "code_len": len(req.code),
                "code_sha256": code_sha,
                "status": result.status,
                "duration_ms": round(elapsed_ms, 2),
            },
        )
        return JSONResponse(result.model_dump(exclude={"code"}))
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "Internal verification failure: %s",
            exc,
            extra={
                "request_id": req_id,
                "prover": req.prover,
                "code_len": len(req.code),
                "code_sha256": code_sha,
            },
        )
        return JSONResponse({"error": "Internal sandbox error"}, status_code=500)
    finally:
        if _MAX_REQUESTS_THRESHOLD > 0 and _TOTAL_REQUESTS >= _MAX_REQUESTS_THRESHOLD and not _DRAINING:
            logger.info(
                "Sandbox request threshold reached (%d/%d); initiating graceful self-recycle",
                _TOTAL_REQUESTS,
                _MAX_REQUESTS_THRESHOLD,
            )
            _DRAINING = True
            try:
                os.kill(os.getpid(), signal.SIGTERM)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to send SIGTERM for self-recycle: %s", exc)


def create_app(registry: SandboxVerifierRegistry | None = None) -> Starlette:
    """Create Starlette ASGI application for the main sandbox listener."""
    routes = [
        Route("/livez", livez_endpoint, methods=["GET"]),
        Route("/readyz", readyz_endpoint, methods=["GET"]),
        Route("/healthz", healthz_endpoint, methods=["GET"]),
        Route("/toolchains", toolchains_endpoint, methods=["GET"]),
        Route("/v1/verify", verify_endpoint, methods=["POST"]),
    ]
    app = Starlette(routes=routes)
    if registry is not None:
        app.state.verifier_registry = registry
    return app


def create_health_app() -> Starlette:
    """Create Starlette ASGI application for loopback-only health listener."""
    routes = [
        Route("/livez", livez_endpoint, methods=["GET"]),
        Route("/readyz", readyz_endpoint, methods=["GET"]),
        Route("/healthz", healthz_endpoint, methods=["GET"]),
    ]
    return Starlette(routes=routes)


def run_healthcheck_cli(path: str = "/healthz") -> int:
    """Execute CLI healthcheck testing loopback health endpoint and main TCP port."""
    health_port = int(get_env("SANDBOX_HEALTH_PORT", "8092"))
    main_port = int(get_env("SANDBOX_PORT", "8091"))

    # 1. Probe loopback health HTTP endpoint
    try:
        url = f"http://127.0.0.1:{health_port}{path}"
        # Hardcoded loopback HTTP probe URL for local container/K8s healthchecks.
        req = urllib.request.Request(url, headers={"User-Agent": "vpi-sandbox-healthcheck"})  # nosec B310
        # Hardcoded loopback HTTP probe URL for local container/K8s healthchecks.
        with urllib.request.urlopen(req, timeout=3.0) as resp:  # nosec B310
            if resp.status != 200:
                print(f"Healthcheck HTTP failed with status {resp.status}", file=sys.stderr)
                return 1
    except Exception as exc:
        print(f"Healthcheck HTTP probe failed: {exc}", file=sys.stderr)
        return 1

    # 2. Check main listener accepts TCP connections
    try:
        with socket.create_connection(("127.0.0.1", main_port), timeout=3.0):
            pass
    except Exception as exc:
        print(f"Healthcheck TCP probe to main port {main_port} failed: {exc}", file=sys.stderr)
        return 1

    return 0


async def serve() -> None:
    """Start main and loopback health Uvicorn servers concurrently."""
    import uvicorn

    reg = get_default_registry()
    _init_security_and_auth(reg)
    reg.warmup()

    host = get_env("SANDBOX_HOST", "0.0.0.0")  # nosec B104
    port = _parse_int_env("VPI_SANDBOX_PORT", 8091, minimum=1)
    health_port = _parse_int_env("VPI_SANDBOX_HEALTH_PORT", 8092, minimum=1)

    tls_cert = get_env("SANDBOX_TLS_CERT_FILE", "").strip() or None
    tls_key = get_env("SANDBOX_TLS_KEY_FILE", "").strip() or None
    tls_ca = get_env("SANDBOX_TLS_CLIENT_CA_FILE", "").strip() or None

    ssl_cert_reqs = ssl.CERT_REQUIRED if tls_ca else ssl.CERT_NONE

    main_app = create_app()
    health_app = create_health_app()

    main_config = uvicorn.Config(
        main_app,
        host=host,
        port=port,
        ssl_certfile=tls_cert,
        ssl_keyfile=tls_key,
        ssl_ca_certs=tls_ca,
        ssl_cert_reqs=ssl_cert_reqs,
        ssl_version=ssl.PROTOCOL_TLS_SERVER,
        ssl_ciphers="ECDHE+AESGCM:ECDHE+CHACHA20:DHE+AESGCM",
        timeout_graceful_shutdown=185,
        access_log=False,
    )
    main_config.load()
    if main_config.ssl is not None:
        main_config.ssl.minimum_version = ssl.TLSVersion.TLSv1_2
    main_server = uvicorn.Server(main_config)

    # Mark draining immediately on external SIGTERM/SIGINT so readiness flips to 503 right away.
    orig_handle_exit = main_server.handle_exit

    def _draining_handle_exit(sig: int, frame: Any) -> None:
        global _DRAINING
        _DRAINING = True
        orig_handle_exit(sig, frame)

    main_server.handle_exit = _draining_handle_exit  # type: ignore[method-assign]

    health_config = uvicorn.Config(
        health_app,
        host="127.0.0.1",
        port=health_port,
        timeout_graceful_shutdown=5,
        access_log=False,
    )
    health_server = uvicorn.Server(health_config)

    # Health server should not install signal handlers
    health_server.install_signal_handlers = lambda: None  # type: ignore[attr-defined]

    main_task = asyncio.create_task(main_server.serve())
    health_task: asyncio.Task[None] | None = None
    try:
        while not main_server.started and not main_task.done():
            await asyncio.sleep(0.05)
        if main_task.done():
            await main_task
            return
        health_task = asyncio.create_task(health_server.serve())
        await main_task
    finally:
        health_server.should_exit = True
        if health_task is not None:
            try:
                await asyncio.wait_for(health_task, timeout=6.0)
            except Exception:  # noqa: BLE001
                health_task.cancel()
