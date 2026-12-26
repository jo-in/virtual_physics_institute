"""Minimal zero-core-dependency sandbox verifier plugin for VIBE (Virtual Institute of Bio Engineering)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agentic_science_sandbox.models import ProverCheckResult

if TYPE_CHECKING:
    from agentic_science_sandbox.registry import SandboxVerifierRegistry


def _run_vibe_stub(
    code: str,
    *,
    timeout_seconds: float = 5.0,
    require_assertion: bool = True,
) -> ProverCheckResult:
    del timeout_seconds, require_assertion
    return ProverCheckResult(
        prover="vibe_stub",
        engine_used="vibe-scaffold-stub",
        code=code,
        status="UNAVAILABLE",
        stdout="",
        stderr="VIBE bio-engineering compute verifiers (Biopython/COBRApy) are not yet enabled in this scaffold.",
        duration_ms=0.0,
    )


def _probe_vibe_stub() -> dict[str, Any]:
    return {"available": False, "engine": "vibe-scaffold-stub"}


def register_vibe_verifiers(registry: SandboxVerifierRegistry) -> None:
    """Register VIBE bio-engineering sandbox verifiers without importing agentic_science_core."""
    registry.register_verifier(
        "vibe_stub",
        _run_vibe_stub,
        _probe_vibe_stub,
        is_native=False,
    )
