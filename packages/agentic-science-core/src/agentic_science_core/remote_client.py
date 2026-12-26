"""HTTP client for remote verification sandbox (vpi-sandbox service)."""

from __future__ import annotations

import json
import logging
import math
import random
import ssl
import threading
import time
from collections.abc import Collection, Sequence
from typing import Any

import httpx
from agentic_science_sandbox.sandbox import get_verifier_auth_token, get_verifier_url

from .env import get_env
from .metrics import set_sandbox_up
from .schemas import ProverCheckResult

logger = logging.getLogger("backend.verifier.remote_client")

MAX_RESPONSE_BYTES = 64 * 1024  # 64 KiB response cap

ALLOWED_ENGINES: frozenset[str] = frozenset(
    {
        "sympy-ast-subprocess",
        "cadabra2-validator",
        "cadabra2-native",
        "cadabra2-sympy-tensor-bridge",
        "lean4-soundness-gate",
        "lean4-native",
        "lean4-lake-physlean",
        "lean4-equational-kernel",
    }
)

_CLIENT: httpx.Client | None = None
_CLIENT_LOCK = threading.Lock()

_TOOLCHAIN_CACHE: dict[str, dict[str, Any]] | None = None
_TOOLCHAIN_CACHE_TIME: float = 0.0
_TOOLCHAIN_LOCK = threading.Lock()

_HEALTH_CACHE: tuple[bool, float] | None = None
_HEALTH_CACHE_TTL = 5.0
_HEALTH_LOCK = threading.Lock()


def _get_ssl_context() -> ssl.SSLContext:
    """Create TLS context enforcing TLS 1.2+ with optional CA bundle and client cert."""
    ca_bundle = get_env("VERIFIER_CA_BUNDLE", "").strip() or None
    client_cert = get_env("VERIFIER_CLIENT_CERT", "").strip() or None
    client_key = get_env("VERIFIER_CLIENT_KEY", "").strip() or None

    ctx = ssl.create_default_context(cafile=ca_bundle)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    if bool(client_cert) != bool(client_key):
        raise RuntimeError(
            "Both VPI_VERIFIER_CLIENT_CERT and VPI_VERIFIER_CLIENT_KEY must be set together for mTLS."
        )
    if client_cert and client_key:
        ctx.load_cert_chain(client_cert, client_key)
    return ctx


def _read_bounded_json(resp: httpx.Response, max_bytes: int = MAX_RESPONSE_BYTES) -> dict[str, Any] | None:
    """Read streamed response body up to `max_bytes` and parse a JSON object."""
    raw = bytearray()
    for chunk in resp.iter_bytes():
        raw.extend(chunk)
        if len(raw) > max_bytes:
            return None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None
    return parsed if isinstance(parsed, dict) else None


def _get_client() -> httpx.Client:
    """Return shared thread-safe httpx.Client for remote sandbox calls."""
    global _CLIENT
    with _CLIENT_LOCK:
        if _CLIENT is None or _CLIENT.is_closed:
            ssl_ctx = _get_ssl_context()
            limits = httpx.Limits(max_connections=16, max_keepalive_connections=8)
            _CLIENT = httpx.Client(
                trust_env=False,
                follow_redirects=False,
                limits=limits,
                verify=ssl_ctx,
            )
        return _CLIENT


def close_remote_sandbox_client() -> None:
    """Close the pooled HTTP client and reset caches."""
    global _CLIENT, _TOOLCHAIN_CACHE, _TOOLCHAIN_CACHE_TIME, _HEALTH_CACHE
    with _CLIENT_LOCK:
        if _CLIENT is not None and not _CLIENT.is_closed:
            try:
                _CLIENT.close()
            except Exception as exc:
                logger.warning("Error closing remote sandbox client: %s", exc)
            _CLIENT = None
    with _TOOLCHAIN_LOCK:
        _TOOLCHAIN_CACHE = None
        _TOOLCHAIN_CACHE_TIME = 0.0
    with _HEALTH_LOCK:
        _HEALTH_CACHE = None


def check_remote_sandbox_health() -> bool:
    """Check GET /healthz on the remote sandbox service (cached for 5s)."""
    global _HEALTH_CACHE
    now = time.perf_counter()
    with _HEALTH_LOCK:
        if _HEALTH_CACHE is not None:
            cached_val, cached_time = _HEALTH_CACHE
            if now - cached_time < _HEALTH_CACHE_TTL:
                return cached_val

    base_url = get_verifier_url()
    if not base_url:
        set_sandbox_up(False)
        with _HEALTH_LOCK:
            _HEALTH_CACHE = (False, now)
        return False

    url = f"{base_url}/healthz"
    ok = False
    try:
        client = _get_client()
        with client.stream("GET", url, timeout=httpx.Timeout(2.0)) as resp:
            if resp.status_code == 200:
                payload = _read_bounded_json(resp)
                ok = payload is not None and payload.get("status") == "ok"
    except Exception as exc:
        logger.debug("Sandbox health check failed: %s", exc)
        ok = False

    set_sandbox_up(ok)
    with _HEALTH_LOCK:
        _HEALTH_CACHE = (ok, time.perf_counter())
    return ok


def fetch_remote_toolchains(
    ttl_seconds: float = 30.0,
    *,
    fallback_provers: Sequence[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Fetch toolchain availability from GET /toolchains on remote sandbox (cached for ttl_seconds)."""
    global _TOOLCHAIN_CACHE, _TOOLCHAIN_CACHE_TIME
    now = time.perf_counter()
    with _TOOLCHAIN_LOCK:
        if _TOOLCHAIN_CACHE is not None and (now - _TOOLCHAIN_CACHE_TIME < ttl_seconds):
            return {k: dict(v) for k, v in _TOOLCHAIN_CACHE.items()}

    prover_names = tuple(fallback_provers) if fallback_provers is not None else ("sympy", "cadabra2", "lean4")
    fallback: dict[str, dict[str, Any]] = {
        name: {"available": False, "isolation": "remote-container"} for name in prover_names
    }

    base_url = get_verifier_url()
    if not base_url:
        return fallback

    token = get_verifier_auth_token()
    headers = {"X-Sandbox-Token": token} if token else {}
    url = f"{base_url}/toolchains"

    try:
        client = _get_client()
        with client.stream("GET", url, headers=headers, timeout=httpx.Timeout(2.0)) as resp:
            if resp.status_code == 200:
                data = _read_bounded_json(resp)
                if data is None:
                    return fallback
                raw = data.get("toolchains") if "toolchains" in data else data.get("provers", data)
                toolchains: dict[str, dict[str, Any]] = {}
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if isinstance(v, dict):
                            tc = dict(v)
                            tc.pop("executable", None)
                            tc["isolation"] = "remote-container"
                            toolchains[str(k)] = tc
                elif isinstance(raw, list):
                    for item in raw:
                        if isinstance(item, dict):
                            name = item.get("prover") or item.get("name") or "unknown"
                            tc = dict(item)
                            tc.pop("executable", None)
                            tc["isolation"] = "remote-container"
                            toolchains[str(name)] = tc
                if toolchains:
                    with _TOOLCHAIN_LOCK:
                        _TOOLCHAIN_CACHE = toolchains
                        _TOOLCHAIN_CACHE_TIME = time.perf_counter()
                    return {k: dict(v) for k, v in toolchains.items()}
    except Exception as exc:
        logger.debug("Failed to fetch remote toolchains: %s", exc)

    return fallback


def run_remote_verification(
    prover: str,
    code: str,
    *,
    timeout_seconds: float = 5.0,
    require_assertion: bool = False,
    allowed_engines: Collection[str] | None = None,
) -> ProverCheckResult:
    """Execute verification request against remote sandbox service."""
    base_url = get_verifier_url()
    if not base_url:
        set_sandbox_up(False)
        return ProverCheckResult(
            prover=prover,
            code=code,
            status="UNAVAILABLE",
            engine_used=f"{prover}-sandbox-unavailable",
            stderr="SANDBOX_UNAVAILABLE: VPI_VERIFIER_URL is not configured",
            duration_ms=0.0,
        )

    token = get_verifier_auth_token()
    headers = {"X-Sandbox-Token": token} if token else {}
    url = f"{base_url}/v1/verify"
    payload = {
        "prover": prover,
        "code": code,
        "timeout_seconds": timeout_seconds,
        "require_assertion": require_assertion,
    }

    try:
        client = _get_client()
    except Exception as exc:
        logger.warning("Failed to initialize remote sandbox client: %s", exc)
        set_sandbox_up(False)
        return ProverCheckResult(
            prover=prover,
            code=code,
            status="UNAVAILABLE",
            engine_used=f"{prover}-sandbox-unavailable",
            stderr=f"SANDBOX_UNAVAILABLE: Client initialization error ({exc.__class__.__name__})",
            duration_ms=0.0,
        )

    backoffs = [0.25, 0.5, 1.0]
    max_wait_seconds = 2.0
    total_waited = 0.0

    last_error_reason = "Unknown infrastructure failure"

    for attempt in range(len(backoffs) + 1):
        # Each attempt gets its own full timeout budget
        attempt_timeout = httpx.Timeout(connect=2.0, read=timeout_seconds + 3.0, write=2.0, pool=2.0)
        try:
            with client.stream(
                "POST",
                url,
                json=payload,
                headers=headers,
                timeout=attempt_timeout,
            ) as resp:
                if resp.status_code == 503:
                    last_error_reason = "Sandbox service saturated (503)"
                    if attempt < len(backoffs):
                        retry_after = resp.headers.get("Retry-After")
                        wait = backoffs[attempt] * random.uniform(0.8, 1.2)  # nosec B311
                        if retry_after:
                            try:
                                wait = max(wait, float(retry_after))
                            except ValueError:
                                pass
                        remaining_budget = max_wait_seconds - total_waited
                        if remaining_budget <= 0:
                            break
                        actual_wait = min(wait, remaining_budget)
                        total_waited += actual_wait
                        time.sleep(actual_wait)
                        continue
                    break

                if resp.status_code in (401, 403):
                    logger.warning("Remote sandbox authentication failure (%d)", resp.status_code)
                    last_error_reason = f"Authentication failure ({resp.status_code})"
                    break

                if resp.status_code == 400:
                    err_body = _read_bounded_json(resp) or {}
                    err_msg = str(err_body.get("error") or "Invalid verification request (400)")[:3000]
                    return ProverCheckResult(
                        prover=prover,
                        code=code,
                        status="FAILED",
                        engine_used=f"{prover}-sandbox",
                        stderr=err_msg,
                        duration_ms=0.0,
                    )

                if resp.status_code == 413:
                    logger.warning("Remote sandbox payload too large (413)")
                    return ProverCheckResult(
                        prover=prover,
                        code=code,
                        status="FAILED",
                        engine_used=f"{prover}-sandbox",
                        stderr="Verification payload too large (413).",
                        duration_ms=0.0,
                    )

                if resp.status_code != 200:
                    last_error_reason = f"HTTP {resp.status_code} from sandbox"
                    break

                # Stream response body with hard cap of 64 KiB
                raw_bytes = bytearray()
                for chunk in resp.iter_bytes():
                    raw_bytes.extend(chunk)
                    if len(raw_bytes) > MAX_RESPONSE_BYTES:
                        logger.warning("Remote sandbox response exceeded 64 KiB cap")
                        last_error_reason = "Response exceeded 64 KiB cap"
                        break
                else:
                    try:
                        data = json.loads(raw_bytes.decode("utf-8"))
                    except Exception as exc:
                        logger.warning("Failed to decode JSON from remote sandbox: %s", exc)
                        last_error_reason = "Malformed JSON response from sandbox"
                        break

                    if not isinstance(data, dict):
                        logger.warning("Remote sandbox returned non-object JSON payload")
                        last_error_reason = "Malformed JSON response from sandbox"
                        break

                    status = data.get("status")
                    if status not in {"VERIFIED", "WARNING", "FAILED"}:
                        logger.warning(
                            "Invalid or disallowed verification status %r from sandbox", status
                        )
                        last_error_reason = f"Disallowed verification status: {status}"
                        break

                    stdout = str(data.get("stdout", ""))[:3000]
                    stderr = str(data.get("stderr", ""))[:3000]
                    try:
                        raw_dur = float(data.get("duration_ms", 0.0))
                        duration_ms = max(0.0, round(raw_dur, 2)) if math.isfinite(raw_dur) else 0.0
                    except (ValueError, TypeError):
                        duration_ms = 0.0

                    engine_used = str(data.get("engine_used", ""))
                    valid_engines = allowed_engines if allowed_engines is not None else ALLOWED_ENGINES
                    if engine_used not in valid_engines:
                        engine_used = f"{prover}-sandbox"

                    set_sandbox_up(True)
                    return ProverCheckResult(
                        prover=prover,
                        code=code,
                        status=status,
                        stdout=stdout,
                        stderr=stderr,
                        duration_ms=duration_ms,
                        engine_used=engine_used,
                    )
                # If break triggered by size cap
                break

        except httpx.ReadTimeout:
            logger.warning("Remote sandbox read timeout for %s check (no retry)", prover)
            return ProverCheckResult(
                prover=prover,
                code=code,
                status="FAILED",
                engine_used=f"{prover}-sandbox",
                stderr=f"Verification timed out after {timeout_seconds:.1f}s.",
                duration_ms=round(timeout_seconds * 1000.0, 2),
            )
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            last_error_reason = f"Connection failed: {exc.__class__.__name__}"
            if attempt < len(backoffs):
                wait = backoffs[attempt] * random.uniform(0.8, 1.2)  # nosec B311
                remaining_budget = max_wait_seconds - total_waited
                if remaining_budget <= 0:
                    break
                actual_wait = min(wait, remaining_budget)
                total_waited += actual_wait
                time.sleep(actual_wait)
                continue
            break
        except Exception as exc:
            logger.warning("Unexpected error communicating with remote sandbox: %s", exc)
            last_error_reason = f"Client error: {exc.__class__.__name__}"
            break

    set_sandbox_up(False)
    return ProverCheckResult(
        prover=prover,
        code=code,
        status="UNAVAILABLE",
        engine_used=f"{prover}-sandbox-unavailable",
        stderr=f"SANDBOX_UNAVAILABLE: {last_error_reason}",
        duration_ms=0.0,
    )
