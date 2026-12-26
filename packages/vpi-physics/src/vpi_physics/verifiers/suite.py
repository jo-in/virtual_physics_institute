"""Unified Multi-Prover Verification Suite Runner & Concurrency Limiter."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentic_science_sandbox.models import ProverCheckResult, VerificationStatus

if TYPE_CHECKING:
    from agentic_science_core.metrics import record_prover_run
    from agentic_science_core.schemas import VerificationArtifact
else:
    try:
        from agentic_science_core.metrics import record_prover_run
    except ImportError:
        def record_prover_run(prover: str, status: str, duration_seconds: float) -> None:
            del prover, status, duration_seconds
            return None

    try:
        from agentic_science_core.schemas import VerificationArtifact
    except ImportError:
        from agentic_science_sandbox.models import VerificationArtifact
from agentic_science_sandbox.sandbox import (
    DEFAULT_MAX_CONCURRENT_VERIFICATIONS as DEFAULT_MAX_CONCURRENT_VERIFICATIONS,
)
from agentic_science_sandbox.sandbox import (
    VERIFICATION_QUEUE_WARN_SECONDS,
    get_lean_timeout_seconds,
    get_max_concurrent_verifications,
    get_sympy_python,
    get_sympy_timeout_seconds,
    get_verification_semaphore,
    get_verifier_mode,
    resolve_verifier_hook,
)
from agentic_science_sandbox.sandbox import (
    reset_verification_semaphore as reset_verification_semaphore,
)

from .cadabra_prover import _resolve_cadabra_binary, run_cadabra_verification
from .coupling import apply_verification_strength
from .lean4_prover import _resolve_lean4_binary, run_lean4_verification
from .sympy_prover import run_sympy_check

logger = logging.getLogger("backend.verifier")


def detect_prover_toolchains() -> dict[str, dict[str, Any]]:
    """Inspect installed native provers and active verified kernel bridges."""
    if get_verifier_mode() == "remote":
        from agentic_science_core.remote_client import fetch_remote_toolchains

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

    code_artifacts: dict[str, str] = {}
    if cadabra_code:
        code_artifacts["cadabra2"] = cadabra_code
    if lean4_code:
        code_artifacts["lean4"] = lean4_code
    extra_artifact_fields: dict[str, Any] = {}
    if "cadabra_code" in VerificationArtifact.model_fields:
        extra_artifact_fields["cadabra_code"] = cadabra_code
    if "lean4_code" in VerificationArtifact.model_fields:
        extra_artifact_fields["lean4_code"] = lean4_code

    artifact = VerificationArtifact(
        code=sympy_code,
        code_artifacts=code_artifacts,
        status=overall,
        stdout="\n".join(stdout_parts)[:4000],
        stderr="\n".join(stderr_parts)[:4000],
        duration_ms=total_ms,
        repair_attempts=repair_attempts,
        patched_by=patched_by,
        checks=checks,
        verification_warnings=extra_warnings,
        **extra_artifact_fields,
    )
    return apply_verification_strength(artifact)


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
                get_max_concurrent_verifications(),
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
