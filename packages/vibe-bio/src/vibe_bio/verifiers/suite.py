"""3-Pillar Bio-Verification Suite orchestrating compute, KB grounding, and rigor/safety checks."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from vibe_bio.mechanism_dag import MechanismDAG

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

from vibe_sandbox_helpers import (
    check_fba_stoichiometric_feasibility,
    check_orf_and_mutation_indexing,
    check_primer_sanity,
    check_thermodynamic_feasibility,
)

from vibe_bio.bio_gateway import BioGatewayClient, build_ebna1_offline_fixtures
from vibe_bio.safety import BiosafetyPolicyGate
from vibe_bio.sandbox_plugin import run_bio_compute
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan

from .bio_kb_verifier import (
    verify_entities_against_kb,
    verify_expression_context_against_kb,
    verify_pathway_edges_against_kb,
)
from .bio_rigor_gate import verify_rigor_and_safety
from .sensitivity import analyze_parameter_sensitivity_async, sensitivity_report_to_check


def _run_structured_offline_sanity_checks(payload: Mapping[str, Any] | None) -> ProverCheckResult | None:
    """Run deterministic offline primer/ORF/stoichiometry/thermodynamic checks when declared in `payload`."""
    if not isinstance(payload, Mapping):
        return None
    domain_payload = payload.get("domain_payload")
    src: Mapping[str, Any] = domain_payload if isinstance(domain_payload, Mapping) else payload

    notes: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []
    ran = False

    primers = src.get("primers")
    if isinstance(primers, Mapping) and primers.get("forward"):
        ran = True
        p_res = check_primer_sanity(
            str(primers["forward"]),
            reverse_primer_seq=str(primers["reverse"]) if primers.get("reverse") else None,
        )
        notes.append(f"primer(len={p_res.length}, GC={p_res.gc_percent}%, Tm={p_res.tm_celsius}C)")
        warnings.extend(p_res.warnings)
        errors.extend(p_res.errors)

    if src.get("cds_sequence"):
        ran = True
        raw_muts = src.get("mutations")
        muts = [str(m) for m in raw_muts] if isinstance(raw_muts, (list, tuple)) else []
        ref_prot = str(src["reference_protein"]) if src.get("reference_protein") else None
        o_res = check_orf_and_mutation_indexing(
            cds_sequence=str(src["cds_sequence"]),
            reference_protein=ref_prot,
            mutations=muts,
        )
        notes.append(f"orf(in_frame={o_res.in_frame}, aa_len={len(o_res.translated_protein)})")
        warnings.extend(o_res.warnings)
        errors.extend(o_res.errors)

    stoich = src.get("stoichiometry")
    if isinstance(stoich, Mapping) and "matrix" in stoich and "lower_bounds" in stoich and "upper_bounds" in stoich:
        ran = True
        f_res = check_fba_stoichiometric_feasibility(
            stoich["matrix"],
            stoich["lower_bounds"],
            stoich["upper_bounds"],
            objective=stoich.get("objective"),
            atom_matrix=stoich.get("atom_matrix"),
            exchange_reaction_indices=stoich.get("exchange_reaction_indices", ()),
        )
        notes.append(f"fba({f_res.status}: {f_res.detail})")
        if not f_res.feasible:
            errors.append(f"FBA/stoichiometric infeasibility: {f_res.detail}")

    thermo = src.get("thermodynamics")
    if isinstance(thermo, Mapping) and "delta_g0_prime_kj_mol" in thermo:
        ran = True
        t_res = check_thermodynamic_feasibility(
            float(thermo["delta_g0_prime_kj_mol"]),
            substrate_concs_m=thermo.get("substrate_concs_m"),
            product_concs_m=thermo.get("product_concs_m"),
            expected_direction=thermo.get("expected_direction", "forward"),
            cycle_rate_pairs=thermo.get("cycle_rate_pairs"),
            haldane_params=thermo.get("haldane_params"),
        )
        notes.append(f"thermo({t_res.detail})")
        if not t_res.feasible:
            errors.extend(t_res.violations)

    if not ran:
        return None

    status: VerificationStatus = "FAILED" if errors else ("WARNING" if warnings else "VERIFIED")
    return ProverCheckResult(
        prover="bio_offline_sanity",
        engine_used="vibe-sandbox-helpers",
        code="structured_payload_checks",
        status=status,
        stdout="; ".join(notes),
        stderr="; ".join(errors or warnings),
    )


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
    mechanism_dag: MechanismDAG | None = None,
    enforce_quantitative_completeness: bool = False,
    run_sensitivity_sweep: bool = True,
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

    offline_chk = _run_structured_offline_sanity_checks(payload)
    if offline_chk is not None:
        checks.append(offline_chk)
        if offline_chk.status == "WARNING":
            warnings.append(offline_chk.stderr or "Offline bio sanity check returned warning.")

    p2 = await verify_entities_against_kb(entities, gw, expected_taxid=expected_taxid)
    checks.append(p2)
    if p2.status == "WARNING":
        warnings.append(p2.stderr or "KB verification returned warning.")

    if isinstance(payload, Mapping):
        src_payload = payload.get("domain_payload") if isinstance(payload.get("domain_payload"), Mapping) else payload
        expr_ctx = src_payload.get("expression_context") if isinstance(src_payload, Mapping) else None
        if isinstance(expr_ctx, Mapping) and isinstance(expr_ctx.get("genes"), (list, tuple)):
            expr_chk = await verify_expression_context_against_kb(
                [str(g) for g in expr_ctx["genes"]],
                gw,
                tissue_uberon_id=str(expr_ctx.get("tissue_uberon_id", "")),
                cell_type_cl_id=str(expr_ctx.get("cell_type_cl_id", "")),
            )
            checks.append(expr_chk)
            if expr_chk.status == "WARNING":
                warnings.append(expr_chk.stderr or "Expression context check returned warning.")

        raw_edges = src_payload.get("pathway_edges") if isinstance(src_payload, Mapping) else None
        if isinstance(raw_edges, (list, tuple)):
            parsed_edges = [
                (str(e[0]), str(e[1]))
                for e in raw_edges
                if isinstance(e, (list, tuple)) and len(e) == 2
            ]
            if parsed_edges:
                edge_chk = await verify_pathway_edges_against_kb(
                    parsed_edges,
                    gw,
                    species_taxid=expected_taxid or 9606,
                )
                checks.append(edge_chk)
                if edge_chk.status == "WARNING":
                    warnings.append(edge_chk.stderr or "Pathway edge check returned warning.")

    p3 = await verify_rigor_and_safety(
        session_id=session_id,
        phase=phase,
        citations=citations,
        validation_plan=validation_plan,
        require_validation_plan=require_validation_plan,
        papers=papers,
        mechanism_dag=mechanism_dag,
        enforce_quantitative_completeness=enforce_quantitative_completeness,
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
