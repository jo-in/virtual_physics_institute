"""3-Pillar Bio-Verification Suite orchestrating compute, KB grounding, and rigor/safety checks."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping, Sequence
from typing import Any

from agentic_science_sandbox.env import get_env
from agentic_science_sandbox.models import (
    ProverCheckResult,
    VerificationArtifact,
    VerificationStatus,
    VerificationTrustLevel,
)
from agentic_science_sandbox.sandbox import get_verification_semaphore

try:
    from agentic_science_core.metrics import record_prover_run
except ImportError:
    def record_prover_run(prover: str, status: str, duration_seconds: float) -> None:
        del prover, status, duration_seconds
        return None

from vibe_bio.bio_gateway import BioGatewayClient, build_ebna1_offline_fixtures
from vibe_bio.safety import BiosafetyPolicyGate
from vibe_bio.sandbox_plugin import run_bio_compute
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan

from .bio_kb_verifier import verify_entities_against_kb
from .bio_rigor_gate import verify_rigor_and_safety
from .sensitivity import analyze_parameter_sensitivity_async, sensitivity_report_to_check


def _default_gateway_allow_network() -> bool:
    return get_env("BIO_GATEWAY_NETWORK", "").strip().lower() in {"1", "true", "yes"}


async def run_bio_verification_suite_async(
    compute_code: str,
    *,
    entities: Sequence[CanonicalBioEntity] = (),
    citations: Sequence[str] = (),
    validation_plan: ExperimentalValidationPlan | None = None,
    require_validation_plan: bool = True,
    papers: Sequence[Any] = (),
    run_sensitivity_sweep: bool = False,
    payload: Mapping[str, Any] | None = None,
    session_id: str = "vibe-session",
    phase: str = "phase2_verify",
    expected_taxid: int | None = 9606,
    gateway: BioGatewayClient | None = None,
    safety_gate: BiosafetyPolicyGate | None = None,
    timeout_seconds: float = 15.0,
    repair_attempts: int = 0,
    patched_by: str | None = None,
) -> VerificationArtifact:
    """Execute Pillar 1 (sandbox compute), Pillar 2 (KB grounding), and Pillar 3 (rigor/safety)."""
    started = time.perf_counter()
    gw = (
        gateway
        if gateway is not None
        else BioGatewayClient(
            offline_fixtures=build_ebna1_offline_fixtures(),
            allow_network=_default_gateway_allow_network(),
        )
    )

    checks: list[ProverCheckResult] = []
    warnings: list[str] = []

    if compute_code.strip():
        sem = get_verification_semaphore()
        async with sem:
            p1 = await asyncio.to_thread(
                run_bio_compute,
                compute_code,
                timeout_seconds=timeout_seconds,
                require_assertion=True,
            )
        checks.append(p1)
        if run_sensitivity_sweep and p1.status == "VERIFIED" and "RESULT_METRIC" in compute_code:
            sens_report = await analyze_parameter_sensitivity_async(
                compute_code,
                timeout_seconds=min(timeout_seconds, 10.0),
            )
            sens_chk = sensitivity_report_to_check(sens_report)
            checks.append(sens_chk)
            if sens_report.fragile_to_unknowns:
                warnings.append(sens_report.summary)
    else:
        p1 = ProverCheckResult(
            prover="bio_compute",
            engine_used="vibe-python-sandbox",
            code="",
            status="WARNING",
            stderr="No quantitative bio-modeling script provided.",
        )
        checks.append(p1)
        warnings.append("No quantitative bio-modeling script provided (Pillar 1 skipped).")

    p2 = await verify_entities_against_kb(entities, gw, expected_taxid=expected_taxid)
    checks.append(p2)
    if p2.status == "WARNING":
        warnings.append(p2.stderr or "KB verification returned warning.")

    p3 = await verify_rigor_and_safety(
        session_id=session_id,
        phase=phase,
        citations=citations,
        validation_plan=validation_plan,
        require_validation_plan=require_validation_plan,
        papers=papers,
        payload=payload or {"compute_code": compute_code},
        gateway=gw,
        safety_gate=safety_gate,
    )
    checks.append(p3)
    if p3.status == "WARNING":
        warnings.append(p3.stderr or "Rigor gate returned warning.")

    for chk in checks:
        record_prover_run(chk.prover, chk.status, chk.duration_ms / 1000.0)

    statuses = {c.status for c in checks}
    overall_status: VerificationStatus
    if "FAILED" in statuses:
        overall_status = "FAILED"
    elif "UNAVAILABLE" in statuses:
        overall_status = "UNAVAILABLE"
    elif p1.status == "VERIFIED" and p2.status in ("VERIFIED", "WARNING") and p3.status == "VERIFIED":
        overall_status = "VERIFIED" if p2.status == "VERIFIED" else "WARNING"
    elif p1.status == "VERIFIED" and not require_validation_plan and p3.status == "WARNING":
        overall_status = "VERIFIED" if p2.status == "VERIFIED" else "WARNING"
    else:
        overall_status = "WARNING"

    # Honest mapping to core VerificationTrustLevel (never imply experimental truth).
    trust_level: VerificationTrustLevel
    if overall_status == "VERIFIED":
        trust_level = "SELF_VERIFIED"
    elif p1.status == "VERIFIED":
        trust_level = "SELF_VERIFIED_WEAK"
    else:
        trust_level = "UNVERIFIED"

    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return VerificationArtifact(
        code=compute_code,
        code_artifacts={"bio_compute": compute_code},
        status=overall_status,
        trust_level=trust_level,
        verification_warnings=warnings,
        stdout="\n---\n".join(c.stdout for c in checks if c.stdout),
        stderr="\n---\n".join(c.stderr for c in checks if c.stderr),
        duration_ms=duration_ms,
        repair_attempts=repair_attempts,
        patched_by=patched_by,
        checks=checks,
    )
