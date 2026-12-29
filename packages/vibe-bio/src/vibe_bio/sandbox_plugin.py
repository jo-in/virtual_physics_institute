"""Minimal zero-core-dependency sandbox verifier plugin for VIBE (Virtual Institute of Bio Engineering)."""

from __future__ import annotations

import importlib.util
from typing import TYPE_CHECKING, Any

from agentic_science_sandbox.models import ProverCheckResult
from agentic_science_sandbox.sandbox import (
    UnsafeVerificationCodeError,
    _execute_python_sandbox,
    get_verifier_mode,
    validate_verification_ast,
)

from .sandbox_helpers import (
    DimensionalConsistencyResult,
    MoleculeAssaySanityResult,
    MutationIndexCheck,
    OrfMutationSanityResult,
    PrimerSanityResult,
    StoichiometricFeasibilityResult,
    ThermodynamicFeasibilityResult,
    check_dimensional_consistency,
    check_fba_stoichiometric_feasibility,
    check_molecule_assay_sanity,
    check_orf_and_mutation_indexing,
    check_primer_sanity,
    check_thermodynamic_feasibility,
)
from .sandbox_profile import VIBE_DEFAULT_TIMEOUT_SECONDS, build_vibe_sandbox_profile

if TYPE_CHECKING:
    from agentic_science_sandbox.registry import SandboxVerifierRegistry

__all__ = [
    "DimensionalConsistencyResult",
    "MoleculeAssaySanityResult",
    "MutationIndexCheck",
    "OrfMutationSanityResult",
    "PrimerSanityResult",
    "StoichiometricFeasibilityResult",
    "ThermodynamicFeasibilityResult",
    "check_dimensional_consistency",
    "check_fba_stoichiometric_feasibility",
    "check_molecule_assay_sanity",
    "check_orf_and_mutation_indexing",
    "check_primer_sanity",
    "check_thermodynamic_feasibility",
    "register_vibe_verifiers",
    "run_bio_compute",
]

_BIO_OPTIONAL_PACKAGES: tuple[str, ...] = ("numpy", "scipy", "sympy", "mpmath", "Bio", "rdkit")


def _detect_bio_packages() -> dict[str, bool]:
    return {pkg: importlib.util.find_spec(pkg) is not None for pkg in _BIO_OPTIONAL_PACKAGES}


def run_bio_compute(
    code: str,
    *,
    timeout_seconds: float = VIBE_DEFAULT_TIMEOUT_SECONDS,
    require_assertion: bool = True,
) -> ProverCheckResult:
    """Execute a quantitative bio-modeling script inside the zero-egress AST-filtered sandbox."""
    profile = build_vibe_sandbox_profile()
    try:
        validate_verification_ast(code, require_assertion=require_assertion, profile=profile)
    except UnsafeVerificationCodeError as exc:
        return ProverCheckResult(
            prover="bio_compute",
            engine_used="vibe-python-sandbox",
            code=code,
            status="FAILED",
            stdout="",
            stderr=f"AST Sandbox Rejection: {exc}",
            duration_ms=0.0,
        )

    try:
        mode = get_verifier_mode()
    except RuntimeError as exc:
        return ProverCheckResult(
            prover="bio_compute",
            engine_used="vibe-python-sandbox",
            code=code,
            status="FAILED",
            stdout="",
            stderr=f"Container Sandbox Error: {exc}",
            duration_ms=0.0,
        )

    if mode == "remote":
        from agentic_science_core.remote_client import run_remote_verification

        return run_remote_verification(
            "bio_compute",
            code,
            timeout_seconds=timeout_seconds,
            require_assertion=require_assertion,
            allowed_engines=profile.allowed_engines,
        )

    return _execute_python_sandbox(
        code=code,
        prover="bio_compute",
        engine_used="vibe-python-sandbox",
        display_code=code,
        timeout_seconds=timeout_seconds,
        require_assertion=require_assertion,
        profile=profile,
    )


def _probe_bio_compute() -> dict[str, Any]:
    packages = _detect_bio_packages()
    return {
        "available": packages["numpy"] and packages["scipy"],
        "engine": "vibe-python-sandbox",
        "packages": packages,
    }


def register_vibe_verifiers(registry: SandboxVerifierRegistry) -> None:
    """Register VIBE bio-engineering sandbox verifiers without importing agentic_science_core."""
    registry.register_verifier(
        "bio_compute",
        run_bio_compute,
        _probe_bio_compute,
        is_native=False,
    )
