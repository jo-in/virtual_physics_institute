"""Domain-specific verification strength checks and search reward scoring for VIBE."""

from __future__ import annotations

from typing import Any

from agentic_science_core.schemas import Proposal, VerificationArtifact
from agentic_science_sandbox.sandbox import count_meaningful_assertions


def apply_bio_verification_strength(
    artifact: VerificationArtifact,
    latex: str = "",
) -> VerificationArtifact:
    """Downgrade passing Pillar 1 scripts containing only trivial/constant/tautological assertions."""
    del latex
    if artifact.status not in ("VERIFIED", "WARNING"):
        return artifact
    if artifact.trust_level in ("SPEC_VERIFIED", "SELF_VERIFIED_WEAK", "UNVERIFIED"):
        return artifact

    code = (artifact.code or artifact.code_artifacts.get("bio_compute") or "").strip()
    if not code:
        return artifact

    if count_meaningful_assertions(code) == 0:
        artifact.trust_level = "SELF_VERIFIED_WEAK"
        msg = "Bio compute check has only trivial/constant assertions (no variable-coupled check)."
        if msg not in artifact.verification_warnings:
            artifact.verification_warnings.append(msg)
    return artifact


def compute_bio_proposal_reward(proposal: Proposal) -> float:
    """Compute a normalized [0.0, 1.0] search reward tailored to VIBE bioengineering signals."""
    verif = proposal.verification
    if verif.status == "FAILED":
        return 0.05
    if verif.status == "UNAVAILABLE":
        avg = float(getattr(proposal, "average_score", 0.0) or 0.0)
        return round(min(1.0, max(0.0, (avg / 10.0) if avg > 0 else 0.45)), 4)

    trust_base: dict[str, float] = {
        "SPEC_VERIFIED": 0.65,
        "TRIANGULATED_VERIFIED": 0.58,
        "ADVERSARIALLY_VERIFIED": 0.55,
        "SELF_VERIFIED": 0.45,
        "SELF_VERIFIED_WEAK": 0.28,
        "UNVERIFIED": 0.18,
    }
    score = trust_base.get(str(verif.trust_level), 0.20)

    avg = float(getattr(proposal, "average_score", 0.0) or 0.0)
    if avg > 0.0:
        score = (0.75 * score) + (0.25 * min(1.0, max(0.0, avg / 10.0)))

    check_statuses = {c.prover: c.status for c in verif.checks}
    if check_statuses.get("bio_kb") == "VERIFIED":
        score += 0.12
    if check_statuses.get("bio_rigor") == "VERIFIED":
        score += 0.10

    if verif.spec_pass_rate is not None:
        score += 0.13 * max(0.0, min(1.0, float(verif.spec_pass_rate)))

    combined_text = " ".join(
        [
            str(proposal.title or ""),
            str(getattr(proposal, "falsifiable_prediction", "") or ""),
            " ".join(str(a) for a in (getattr(proposal, "assumptions", None) or [])),
            str(getattr(proposal, "domain_payload", None) or ""),
        ]
    ).lower()
    if any(tok in combined_text for tok in ("counter-screen", "counterscreen", "isogenic", "negative control")):
        score += 0.04
    if any(tok in combined_text for tok in ("abort", "falsif", "confounder")):
        score += 0.03

    return round(max(0.0, min(1.0, score)), 4)


def build_bio_validation_note(proposal: Any) -> str:
    """Tiny helper summarizing bio reward components for debugging/telemetry."""
    return f"reward={compute_bio_proposal_reward(proposal):.4f}"
