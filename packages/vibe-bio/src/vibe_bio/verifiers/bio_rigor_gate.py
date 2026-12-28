"""Pillar 3 — Citation Integrity, Confounder Rigor, and Biosafety Policy Gate."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any

from agentic_science_core.contracts import SafetyVerdict
from agentic_science_sandbox.models import ProverCheckResult

from vibe_bio.bio_gateway import BioGatewayClient
from vibe_bio.safety import BiosafetyPolicyGate
from vibe_bio.schemas import ExperimentalValidationPlan

_REQUIRED_PLAN_FIELDS: tuple[str, ...] = (
    "assay_type",
    "model_system",
    "perturbation",
    "positive_control",
    "negative_control",
    "dominant_confounder",
    "disambiguating_control",
    "quantitative_readout",
    "falsification_criterion",
    "abort_threshold",
)


async def verify_rigor_and_safety(
    *,
    session_id: str,
    phase: str,
    citations: Sequence[str],
    validation_plan: ExperimentalValidationPlan | None,
    payload: Mapping[str, Any],
    gateway: BioGatewayClient,
    safety_gate: BiosafetyPolicyGate | None = None,
) -> ProverCheckResult:
    """Run Pillar 3 checks: biosafety gate, citation resolution, and confounder-hardened validation plan."""
    started = time.perf_counter()
    gate = safety_gate if safety_gate is not None else BiosafetyPolicyGate()
    decision = gate.evaluate(session_id=session_id, phase=phase, payload=payload)
    if decision.verdict == SafetyVerdict.BLOCK:
        return ProverCheckResult(
            prover="bio_rigor",
            engine_used="vibe-rigor-gate",
            code=f"phase={phase}",
            status="FAILED",
            stdout="",
            stderr=f"[{decision.rule_id}] {decision.reason}",
            duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        )

    notes: list[str] = [f"Biosafety gate: {decision.verdict.value} ({decision.rule_id})."]
    errors: list[str] = []

    for cit in citations:
        rec = await gateway.resolve_citation(cit)
        if rec is None or not rec.get("resolved"):
            errors.append(f"Unresolved citation identifier: {cit}.")
        else:
            notes.append(f"Citation resolved: {cit}.")

    if validation_plan is None:
        errors.append("Missing ExperimentalValidationPlan.")
    else:
        for field_name in _REQUIRED_PLAN_FIELDS:
            val = str(getattr(validation_plan, field_name, "")).strip()
            if not val:
                errors.append(f"ExperimentalValidationPlan missing required field: {field_name}.")
        if not errors:
            notes.append("Validation plan includes dominant confounder, disambiguating control, and abort threshold.")

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return ProverCheckResult(
        prover="bio_rigor",
        engine_used="vibe-rigor-gate",
        code=f"citations={len(citations)}",
        status="FAILED" if errors else "VERIFIED",
        stdout="\n".join(notes),
        stderr="\n".join(errors),
        duration_ms=elapsed_ms,
    )
