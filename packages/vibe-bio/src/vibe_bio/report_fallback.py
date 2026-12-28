"""Zero-LLM-cost DBTL Decision Card and mechanistic fallback report builders for VIBE."""

from __future__ import annotations

from typing import Any

from .schemas import BioDecisionCard


def _render_decision_card_markdown(card: BioDecisionCard) -> str:
    lines = [
        "# Part I — DBTL Decision Card & Plain-Language Summary",
        "",
        f"**Trust Tier:** `{card.trust_tier}`",
        "",
        "## Hypothesis Summary",
        card.hypothesis_summary or "No hypothesis summary provided.",
        "",
        "## Contradictions & Open Unknowns",
    ]
    if card.contradictions_and_unknowns:
        lines.extend(f"- {item}" for item in card.contradictions_and_unknowns)
    else:
        lines.append("- None recorded yet.")

    lines.extend(["", "## Top Failure Modes"])
    if card.top_failure_modes:
        lines.extend(f"- {item}" for item in card.top_failure_modes)
    else:
        lines.append("- None recorded yet.")

    if card.fragile_parameters:
        lines.extend(["", "## Fragile / Unmeasured Parameters"])
        lines.extend(f"- {param}" for param in card.fragile_parameters)

    return "\n".join(lines)


def build_vibe_ste100_fallback(session: Any, winner: Any, final_verif: Any) -> str:
    """Build Part I fallback summarizing trust status, verification warnings, and decision context."""
    del session
    status = getattr(final_verif, "status", "PENDING")
    trust = getattr(final_verif, "trust_level", "UNVERIFIED")
    warnings = list(getattr(final_verif, "verification_warnings", []) or [])
    title = getattr(winner, "title", "") or getattr(winner, "proposal_id", "Candidate Hypothesis")

    card = BioDecisionCard(
        hypothesis_summary=(
            f"Candidate '{title}' finished with verification status `{status}` (core trust level `{trust}`). "
            "Treat in-silico checks as hypothesis prioritization, not experimental proof."
        ),
        trust_tier="MODEL_CONSERVATION_CHECKED" if status == "VERIFIED" else "UNVERIFIED",
        contradictions_and_unknowns=warnings or ["Parameter sensitivity and wet-lab validation are still required."],
    )
    return _render_decision_card_markdown(card)


def build_vibe_paper_fallback(session: Any, winner: Any, final_verif: Any) -> str:
    """Build Part II fallback with verification checks and wet-lab confounder checklist."""
    del session
    title = getattr(winner, "title", "") or getattr(winner, "proposal_id", "Candidate Hypothesis")
    checks = list(getattr(final_verif, "checks", []) or [])
    lines = [
        "# Part II — Mechanistic Analysis, Contradictions & Validation Matrix",
        "",
        f"## Candidate: {title}",
        "",
        "## Pillar Verification Summary",
    ]
    if checks:
        for chk in checks:
            lines.append(f"- **{chk.prover}**: `{chk.status}` ({chk.engine_used})")
            if chk.stderr:
                lines.append(f"  - Note: {chk.stderr}")
    else:
        lines.append("- No pillar checks executed.")

    lines.extend(
        [
            "",
            "## Required Wet-Lab Validation Controls",
            "- Dominant non-mechanistic confounder identified",
            "- Specific disambiguating control (e.g., matched EBV-negative counter-screen where applicable)",
            "- Positive and vehicle/non-targeting negative controls",
            "- Quantitative readout, replicate/power plan, falsification criterion, and abort threshold",
        ]
    )
    return "\n".join(lines)
