"""Domain-agnostic custom-problem fallback formatters for Phase 5 reports."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..schemas import Proposal, VerificationArtifact

if TYPE_CHECKING:
    from .session import DeliberationSession


def build_custom_ste100_fallback(
    session: DeliberationSession,
    winner: Proposal,
    final_verif: VerificationArtifact,
) -> str:
    """Assemble an honest plain-language summary, delegating to the active DomainPlugin if available."""
    plugin = getattr(session, "plugin", None)
    if plugin is not None and hasattr(plugin, "build_ste100_fallback"):
        return str(plugin.build_ste100_fallback(session, winner, final_verif))

    prediction = (
        winner.falsifiable_prediction.strip()
        or "No falsifiable prediction was recorded."
    )
    return (
        "### 1. What Problem We Studied\n"
        f"The team studied this problem: {session.problem.strip()}\n\n"
        "### 2. Selected Solution\n"
        f"The selected proposal is {winner.proposal_id} ({winner.title}).\n"
        f"Target domain scope: {winner.physical_regime or 'General'}.\n\n"
        "### 3. Verification Status\n"
        f"Automated verification returned `{final_verif.status}`.\n\n"
        "### 4. How Scientists Can Test It\n"
        f"{prediction}\n"
    )


def build_custom_paper_fallback(
    session: DeliberationSession,
    winner: Proposal,
    final_verif: VerificationArtifact,
) -> str:
    """Assemble a technical report fallback, delegating to the active DomainPlugin if available."""
    plugin = getattr(session, "plugin", None)
    if plugin is not None and hasattr(plugin, "build_paper_fallback"):
        return str(plugin.build_paper_fallback(session, winner, final_verif))

    assumptions_md = (
        "\n".join(f"- {a}" for a in winner.assumptions)
        if winner.assumptions
        else "- None explicitly enumerated."
    )
    steps_md = (
        "\n".join(
            f"{s.step_number}. {s.statement}" + (f"\n   $$\n   {s.latex}\n   $$" if s.latex else "")
            for s in winner.steps
        )
        if winner.steps
        else "1. No structured derivation steps recorded."
    )
    limits_md = (
        "\n".join(f"- {lim}" for lim in winner.limiting_cases)
        if winner.limiting_cases
        else "- None explicitly enumerated."
    )
    papers_md = (
        "\n".join(f"- `{p.arxiv_id}` — *{p.title}*" for p in session.papers)
        if session.papers
        else "- No external references pinned."
    )
    open_critiques = [c for c in session.critiques if not c.resolved]
    critiques_md = (
        "\n".join(
            f"- **[{c.severity}] {c.target_proposal_id}#Step{c.target_step_number}** "
            f"({c.reviewer_name}): {c.objection}"
            for c in open_critiques
        )
        if open_critiques
        else "- No unresolved objections recorded."
    )
    ansatz_block = (
        f"$$\n{winner.core_ansatz_latex}\n$$"
        if winner.core_ansatz_latex
        else "_No formal expression recorded._"
    )
    return (
        f"### Abstract\n"
        f"Fallback synthesis assembled from verified session state for: {session.problem.strip()}\n\n"
        f"### 1. Problem Formulation & Scope of Validity\n"
        f"**Scope:** {winner.physical_regime or 'General'}\n\n"
        f"**Assumptions:**\n{assumptions_md}\n\n"
        f"### 2. Literature Context\n{papers_md}\n\n"
        f"### 3. Formal Solution & Derivation Steps\n{ansatz_block}\n\n{steps_md}\n\n"
        f"**Boundary / Limiting Cases:**\n{limits_md}\n\n"
        f"### 4. Falsifiable Prediction\n"
        f"{winner.falsifiable_prediction or 'Not specified.'}\n\n"
        f"### 5. Adversarial Audit & Open Limitations\n"
        f"Final Verification Status: `{final_verif.status}`\n\n{critiques_md}\n"
    )
