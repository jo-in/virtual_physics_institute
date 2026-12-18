"""Honest custom-problem fallback formatters for Phase 5 reports."""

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
    """Assemble an honest ASD-STE100 summary from session state without preset bleed."""
    prediction = (
        winner.falsifiable_prediction.strip()
        or "No falsifiable prediction was recorded."
    )
    return (
        "### 1. What Problem We Studied\n"
        f"The institute studied this problem: {session.problem.strip()}\n\n"
        "### 2. Selected Solution\n"
        f"The selected proposal is {winner.proposal_id} ({winner.title}).\n"
        f"It targets this physical regime: {winner.physical_regime}.\n\n"
        "### 3. Verification Status\n"
        f"Automated multi-prover verification returned `{final_verif.status}`.\n\n"
        "### 4. How Scientists Can Test It\n"
        f"{prediction}\n"
    )


def build_custom_paper_fallback(
    session: DeliberationSession,
    winner: Proposal,
    final_verif: VerificationArtifact,
) -> str:
    """Assemble a problem-specific technical paper fallback from session state."""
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
        else "- No external arXiv preprints pinned."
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
        else "_No ansatz LaTeX recorded._"
    )
    return (
        f"### Abstract\n"
        f"Fallback synthesis assembled from verified session state for: {session.problem.strip()}\n\n"
        f"### 1. Problem Formulation & Regime of Validity\n"
        f"**Regime:** {winner.physical_regime}\n\n"
        f"**Assumptions:**\n{assumptions_md}\n\n"
        f"### 2. Literature Context\n{papers_md}\n\n"
        f"### 3. Governing Ansatz & Derivation Steps\n{ansatz_block}\n\n{steps_md}\n\n"
        f"**Limiting Cases:**\n{limits_md}\n\n"
        f"### 4. Falsifiable Prediction\n"
        f"{winner.falsifiable_prediction or 'Not specified.'}\n\n"
        f"### 5. Adversarial Audit & Open Limitations\n"
        f"Final Verification Status: `{final_verif.status}`\n\n{critiques_md}\n"
    )
