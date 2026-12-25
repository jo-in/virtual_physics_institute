"""Unified Multi-Prover Verification Suite Runner & Concurrency Limiter."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.env import get_env
from ..metrics import record_prover_run
from ..schemas import ProverCheckResult, VerificationArtifact, VerificationStatus
from .cadabra_prover import _resolve_cadabra_binary, run_cadabra_verification
from .coupling import apply_verification_strength
from .lean4_prover import _resolve_lean4_binary, run_lean4_verification
from .sandbox import (
    get_lean_timeout_seconds,
    get_sympy_python,
    get_sympy_timeout_seconds,
    get_verifier_mode,
    resolve_verifier_hook,
)
from .sympy_prover import run_sympy_check

logger = logging.getLogger("backend.verifier")

DEFAULT_MAX_CONCURRENT_VERIFICATIONS = 4
VERIFICATION_QUEUE_WARN_SECONDS = 1.0

_VERIFY_SEMAPHORE: asyncio.Semaphore | None = None
_VERIFY_SEMAPHORE_LOOP: asyncio.AbstractEventLoop | None = None
_VERIFY_SEMAPHORE_LIMIT: int | None = None


def detect_prover_toolchains() -> dict[str, dict[str, Any]]:
    """Inspect installed native provers and active verified kernel bridges."""
    if get_verifier_mode() == "remote":
        from .remote_client import fetch_remote_toolchains

        return fetch_remote_toolchains()

    sympy_python = get_sympy_python()
    cdb_resolver = resolve_verifier_hook("_resolve_cadabra_binary", _resolve_cadabra_binary)
    lean_resolver = resolve_verifier_hook("_resolve_lean4_binary", _resolve_lean4_binary)
    cdb_bin = cdb_resolver()
    lean_bin, lake_bin = lean_resolver()
    physlean_dir = os.environ.get("PHYSLEAN_PROJECT_DIR", "")
    has_physlean_project = bool(physlean_dir and Path(physlean_dir).is_dir() and lake_bin)

    return {
        "sympy": {
            "available": True,
            "native": True,
            "engine": "sympy-ast-subprocess",
            "executable": sympy_python,
            "capabilities": [
                "dimensional_analysis",
                "asymptotic_series",
                "symbolic_identities",
                "scipy_numerical_integration",
                "mpmath_high_precision",
            ],
        },
        "cadabra2": {
            "available": True,
            "native": bool(cdb_bin),
            "engine": "cadabra2-native" if cdb_bin else "cadabra2-sympy-tensor-bridge",
            "executable": cdb_bin or sympy_python,
            "capabilities": [
                "butler_portugal_canonicalisation",
                "riemann_ & _yang_mills_bianchi_identities",
                "4d_dirac_chiral_fierz_identities",
                "symmetric_antisymmetric_contractions",
            ],
        },
        "lean4": {
            "available": True,
            "native": bool(lean_bin),
            "physlean_workspace": has_physlean_project,
            "engine": (
                "lean4-lake-physlean"
                if has_physlean_project
                else ("lean4-native" if lean_bin else "lean4-equational-kernel")
            ),
            "executable": lean_bin or sympy_python,
            "capabilities": [
                "no_sorry_soundness_gate",
                "physlean_theorem_header_validation",
                "calc_chain_step_verification",
                "universal_algebraic_goal_discharge",
            ],
        },
    }


def run_verification_suite(
    sympy_code: str,
    cadabra_code: str = "",
    lean4_code: str = "",
    timeout_seconds: float | None = None,
    repair_attempts: int = 0,
    patched_by: str | None = None,
) -> VerificationArtifact:
    """Run SymPy alongside optional Cadabra2 tensor CAS and Lean 4 / PhysLean formal proof checks."""
    sympy_timeout = (
        get_sympy_timeout_seconds() if timeout_seconds is None else float(timeout_seconds)
    )
    lean_timeout = (
        max(sympy_timeout, get_lean_timeout_seconds())
        if timeout_seconds is None
        else max(float(timeout_seconds), 8.0)
    )
    checks: list[ProverCheckResult] = [
        run_sympy_check(sympy_code, timeout_seconds=sympy_timeout)
    ]
    if checks[-1].status != "UNAVAILABLE" and cadabra_code and cadabra_code.strip():
        checks.append(run_cadabra_verification(cadabra_code, timeout_seconds=sympy_timeout))
    if checks[-1].status != "UNAVAILABLE" and lean4_code and lean4_code.strip():
        checks.append(run_lean4_verification(lean4_code, timeout_seconds=lean_timeout))

    for chk in checks:
        record_prover_run(chk.prover, chk.status, chk.duration_ms / 1000.0)

    total_ms = round(sum(c.duration_ms for c in checks), 2)
    extra_warnings: list[str] = []
    if any(c.status == "FAILED" for c in checks):
        overall: VerificationStatus = "FAILED"
    elif any(c.status == "UNAVAILABLE" for c in checks):
        overall = "UNAVAILABLE"
    elif any(c.status == "WARNING" and c.engine_used != "lean4-equational-kernel" for c in checks):
        overall = "WARNING"
    else:
        overall = "VERIFIED"
        if any(c.status == "WARNING" and c.engine_used == "lean4-equational-kernel" for c in checks):
            extra_warnings.append(
                "Lean 4 binary unavailable; checked symbolically via SymPy equational kernel (not a formal Lean proof)."
            )

    stdout_parts = [
        f"[{c.prover.upper()} · {c.engine_used}] {c.stdout}"
        for c in checks
        if c.stdout
    ]
    stderr_parts = [
        f"[{c.prover.upper()} · {c.engine_used}] {c.stderr}"
        for c in checks
        if c.stderr
    ]

    artifact = VerificationArtifact(
        code=sympy_code,
        cadabra_code=cadabra_code,
        lean4_code=lean4_code,
        status=overall,
        stdout="\n".join(stdout_parts)[:4000],
        stderr="\n".join(stderr_parts)[:4000],
        duration_ms=total_ms,
        repair_attempts=repair_attempts,
        patched_by=patched_by,
        checks=checks,
        verification_warnings=extra_warnings,
    )
    return apply_verification_strength(artifact)


def get_max_concurrent_verifications() -> int:
    """Return configured max concurrent verification suites (ASC_MAX_CONCURRENT_VERIFICATIONS / VPI_MAX_CONCURRENT_VERIFICATIONS)."""
    raw = get_env("MAX_CONCURRENT_VERIFICATIONS", "")
    if not raw.strip():
        return DEFAULT_MAX_CONCURRENT_VERIFICATIONS
    try:
        parsed = int(raw.strip())
    except ValueError:
        logger.warning(
            "Invalid VPI_MAX_CONCURRENT_VERIFICATIONS=%r; using default %d",
            raw,
            DEFAULT_MAX_CONCURRENT_VERIFICATIONS,
        )
        return DEFAULT_MAX_CONCURRENT_VERIFICATIONS
    return max(1, parsed)


def reset_verification_semaphore() -> None:
    """Clear the cached verification semaphore (primarily for tests changing env config)."""
    global _VERIFY_SEMAPHORE, _VERIFY_SEMAPHORE_LOOP, _VERIFY_SEMAPHORE_LIMIT
    _VERIFY_SEMAPHORE = None
    _VERIFY_SEMAPHORE_LOOP = None
    _VERIFY_SEMAPHORE_LIMIT = None


def get_verification_semaphore() -> asyncio.Semaphore:
    """Return a loop-local bounded semaphore matching VPI_MAX_CONCURRENT_VERIFICATIONS."""
    global _VERIFY_SEMAPHORE, _VERIFY_SEMAPHORE_LOOP, _VERIFY_SEMAPHORE_LIMIT
    loop = asyncio.get_running_loop()
    limit = get_max_concurrent_verifications()
    if (
        _VERIFY_SEMAPHORE is None
        or _VERIFY_SEMAPHORE_LOOP is not loop
        or _VERIFY_SEMAPHORE_LIMIT != limit
    ):
        _VERIFY_SEMAPHORE = asyncio.Semaphore(limit)
        _VERIFY_SEMAPHORE_LOOP = loop
        _VERIFY_SEMAPHORE_LIMIT = limit
    return _VERIFY_SEMAPHORE


async def run_verification_suite_async(
    sympy_code: str,
    cadabra_code: str = "",
    lean4_code: str = "",
    timeout_seconds: float | None = None,
    repair_attempts: int = 0,
    patched_by: str | None = None,
    *,
    runner: Callable[..., VerificationArtifact] | None = None,
) -> VerificationArtifact:
    """Run `run_verification_suite` in a worker thread bounded by `_VERIFY_SEMAPHORE`."""
    sem = get_verification_semaphore()
    t0 = time.monotonic()
    async with sem:
        wait_s = time.monotonic() - t0
        warn_threshold = resolve_verifier_hook(
            "VERIFICATION_QUEUE_WARN_SECONDS", VERIFICATION_QUEUE_WARN_SECONDS
        )
        if wait_s > warn_threshold:
            logger.warning(
                "Verification request waited %.2fs for concurrency semaphore (limit=%d)",
                wait_s,
                _VERIFY_SEMAPHORE_LIMIT or get_max_concurrent_verifications(),
            )
        fn = runner or run_verification_suite
        return await asyncio.to_thread(
            fn,
            sympy_code,
            cadabra_code,
            lean4_code,
            timeout_seconds,
            repair_attempts,
            patched_by,
        )
