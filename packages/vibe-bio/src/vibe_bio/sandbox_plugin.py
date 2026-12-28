"""Minimal zero-core-dependency sandbox verifier plugin for VIBE (Virtual Institute of Bio Engineering)."""

from __future__ import annotations

import importlib.util
from typing import TYPE_CHECKING, Any

from agentic_science_sandbox.models import ProverCheckResult
from agentic_science_sandbox.sandbox import _execute_python_sandbox

from .sandbox_profile import VIBE_DEFAULT_TIMEOUT_SECONDS, build_vibe_sandbox_profile

if TYPE_CHECKING:
    from agentic_science_sandbox.registry import SandboxVerifierRegistry

_BIO_OPTIONAL_PACKAGES: tuple[str, ...] = ("numpy", "scipy", "sympy", "mpmath", "Bio", "rdkit", "cobra")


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
