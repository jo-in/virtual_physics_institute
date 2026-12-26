"""Minimal zero-core-dependency sandbox verifier plugin for VCI (Virtual Chemistry Institute)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentic_science_sandbox.models import ProverCheckResult

if TYPE_CHECKING:
    from agentic_science_sandbox.registry import SandboxVerifierRegistry


def _run_chemistry_stub(
    code: str,
    *,
    timeout_seconds: float = 5.0,
    require_assertion: bool = True,
) -> ProverCheckResult:
    del timeout_seconds, require_assertion
    return ProverCheckResult(
        prover="chemistry_stub",
        engine_used="vci-scaffold-stub",
        code=code,
        status="UNAVAILABLE",
        stdout="",
        stderr="VCI chemistry compute verifiers (RDKit/SciPy) are not yet enabled in this scaffold.",
        duration_ms=0.0,
    )


def _probe_chemistry_stub() -> dict[str, Any]:
    return {"available": False, "engine": "vci-scaffold-stub"}


def register_chemistry_verifiers(registry: SandboxVerifierRegistry) -> None:
    """Register VCI chemistry sandbox verifiers without importing agentic_science_core."""
    registry.register_verifier(
        "chemistry_stub",
        _run_chemistry_stub,
        _probe_chemistry_stub,
        is_native=False,
    )
