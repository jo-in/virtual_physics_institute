"""Physics-specific proposal reward scoring (including Cadabra2 and Lean 4 prover bonuses)."""

from __future__ import annotations

from agentic_science_core.schemas import Proposal


def compute_physics_proposal_reward(proposal: Proposal) -> float:
    """Map frozen constraint spec + multi-prover verification + trust provenance + rubric into [0, 1]."""
    if proposal.verification.status == "FAILED":
        return 0.12
    if proposal.verification.status == "UNAVAILABLE":
        base = (proposal.average_score / 10.0) if proposal.average_score > 0 else 0.50
        return round(min(1.0, max(0.0, base)), 4)

    rubric_base = (proposal.average_score / 10.0) if proposal.average_score > 0 else 0.80
    if (
        proposal.verification.spec_checks_total > 0
        and proposal.verification.spec_pass_rate is not None
    ):
        base = (0.65 * proposal.verification.spec_pass_rate) + (0.35 * rubric_base)
    else:
        base = rubric_base

    if proposal.verification.status == "WARNING":
        return round(min(1.0, max(0.15, base - 0.10)), 4)

    prover_bonus = 0.0
    for chk in proposal.verification.checks:
        if chk.prover in ("cadabra2", "lean4") and chk.status == "VERIFIED":
            prover_bonus += 0.03
    if proposal.generation >= 2:
        prover_bonus += 0.03
    if proposal.verification.trust_level == "SPEC_VERIFIED":
        prover_bonus += 0.09
    elif proposal.verification.trust_level == "TRIANGULATED_VERIFIED":
        prover_bonus += 0.07
    elif proposal.verification.trust_level == "ADVERSARIALLY_VERIFIED":
        prover_bonus += 0.04
    elif proposal.verification.trust_level == "SELF_VERIFIED_WEAK":
        return round(min(1.0, max(0.20, base + prover_bonus - 0.06)), 4)

    return round(min(1.0, max(0.0, base + prover_bonus)), 4)
