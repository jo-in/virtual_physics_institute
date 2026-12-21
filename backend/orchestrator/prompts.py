"""Prompt construction helpers for VPI deliberation phases and MCTS branches."""

from __future__ import annotations

import json
from typing import Any

from ..schemas import ArxivPaper, Proposal

NO_FORMAT_INSTRUCTION = (
    "In generated verification scripts, do not use .format() or format(); "
    "use f-strings or explicit string concatenation instead."
)


def build_phase1_proposal_prompt(
    problem: str,
    directives: list[str],
    papers: list[ArxivPaper],
) -> str:
    """Build user prompt for isolated Phase-1 ansatz brainstorming."""
    arxiv_constraints = [f"{p.arxiv_id}: {p.constraint_text}" for p in papers]
    return (
        f"Problem: {problem}\n"
        f"Chair Directives: {directives}\n"
        f"arXiv Constraints: {arxiv_constraints}\n"
        "Propose an independent physics derivation graph in JSON with keys: "
        "title, physical_regime, assumptions (list[str]), core_ansatz_latex, "
        "steps (list[{step_number, statement, latex}]), limiting_cases (list[str]), "
        "falsifiable_prediction, sympy_code, cadabra_code (optional), lean4_code (optional).\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def build_repair_patch_prompt(
    compressed_blackboard: str,
    prop: Proposal,
) -> str:
    """Build user prompt for Phase-2 inner multi-prover self-repair."""
    extra_code = ""
    if prop.verification.cadabra_code:
        extra_code += f"\nFailed Cadabra2 code:\n{prop.verification.cadabra_code}"
    if prop.verification.lean4_code:
        extra_code += f"\nFailed Lean 4 code:\n{prop.verification.lean4_code}"
    return (
        f"Blackboard: {compressed_blackboard}\n"
        f"Target Proposal: {prop.proposal_id} ({prop.title})\n"
        f"Failed SymPy code:\n{prop.verification.code}{extra_code}\n"
        f"Error:\n{prop.verification.stderr}\n"
        "Return JSON: {explanation, new_ansatz_latex, patched_sympy_code, "
        "patched_cadabra_code, patched_lean4_code}\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def build_phase2_audit_prompt(audit_digest: list[dict[str, Any]]) -> str:
    """Build user prompt for referee verification audit & independent adversarial checks in Compute Lab."""
    return (
        f"Verification Digest: {json.dumps(audit_digest)}\n"
        "Inspect every proposal's core_ansatz_latex, sympy_code, trust_level, verification_warnings, "
        "and prover outputs for dimensional slips, sign/prefactor errors, broken symmetries, "
        "tautological assertions, or scripts uncoupled from the claimed ansatz. "
        "Note that UNAVAILABLE status means the check did not run due to infrastructure outage "
        "and must not produce fatal_flags.\n"
        "Return JSON: {\n"
        "  fatal_flags: list[str],\n"
        "  summary: str,\n"
        "  suspicious_proposal_ids: list[str] (optional; VERIFIED proposals whose self-check is weak/uncoupled),\n"
        "  adversarial_checks: list[{target_proposal_id, rationale, sympy_code}] "
        "(optional; independent SymPy scripts with non-trivial asserts testing a VERIFIED proposal's "
        "claimed formula, limits, or symmetries)\n"
        "}.\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def build_critique_prompt(
    compressed_blackboard: str,
    target_prop: Proposal,
    round_number: int,
    prior_for_target: list[dict[str, Any]],
) -> str:
    """Build user prompt for a Phase-3 step-pinned critique."""
    prior_section = ""
    if round_number >= 2 or prior_for_target:
        prior_section = (
            f"Prior Critiques on {target_prop.proposal_id}: {json.dumps(prior_for_target)}\n"
            "Raise a NEW step-pinned objection or follow up on an UNRESOLVED critique; "
            "do not repeat earlier objections.\n"
        )
    return (
        f"Compressed Blackboard: {compressed_blackboard}\n"
        f"Target Proposal: {target_prop.proposal_id} ({target_prop.title})\n"
        f"{prior_section}"
        "Return JSON: {target_step_number, severity, objection, suggested_fix_latex, rebuttal, resolved}"
    )


def build_rebuttal_prompt(
    target_prop: Proposal,
    severity_val: Any,
    objection_text: str,
) -> str:
    """Build user prompt for an author's Phase-3 technical rebuttal."""
    return (
        f"Target Proposal: {target_prop.proposal_id} ({target_prop.title})\n"
        f"Severity: {severity_val}\n"
        f"Objection on {target_prop.proposal_id}: {objection_text}\n"
        "Return JSON: {rebuttal, resolved}"
    )


def build_rubric_ballot_prompt(
    compressed_blackboard: str,
    eligible_targets: list[Proposal],
) -> str:
    """Build user prompt for Phase-4 multi-axis rubric scoring."""
    return (
        f"Compressed Blackboard: {compressed_blackboard}\n"
        f"Score ONLY these non-self proposals: {[p.proposal_id for p in eligible_targets]}.\n"
        "Return JSON: {ballots: [{target_proposal_id, mathematical_consistency, "
        "limiting_case_recovery, empirical_compatibility, falsifiability, rationale}]}"
    )


def build_mcts_expansion_prompt(
    node_id: str,
    branch_label: str,
    checkpoint_bb_json: str,
) -> str:
    """Build user prompt for expanding a child MCTS checkpoint."""
    return (
        f"Checkpointed Blackboard ({node_id}): {checkpoint_bb_json}\n"
        f"Parent Branch: {branch_label}\n"
        "Expand a refined physics derivation resolving open critiques. "
        "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
        "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def build_mcts_fork_prompt(
    parent_node_id: str,
    checkpoint_bb_json: str,
    directive_note: str,
) -> str:
    """Build user prompt for manually forking an MCTS checkpoint."""
    return (
        f"Restored Checkpoint ({parent_node_id}): {checkpoint_bb_json}\n"
        f"Fork Directive: {directive_note}\n"
        "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
        "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def build_beam_expansion_prompt(
    parent_proposal_id: str,
    parent_title: str,
    depth: int,
    beam_width: int,
    checkpoint_bb_json: str,
    sibling_summaries: list[str],
) -> str:
    """Build user prompt for expanding a surviving branch in verifier-guided Beam Search."""
    siblings_note = (
        f"Competing Beam Branches (differentiate your refinement from these): {sibling_summaries}\n"
        if sibling_summaries
        else ""
    )
    return (
        f"Checkpointed Blackboard: {checkpoint_bb_json}\n"
        f"Beam Depth {depth} (width={beam_width}) — Expanding {parent_proposal_id}: {parent_title}\n"
        f"{siblings_note}"
        "Refine this derivation, resolve open critiques, and strengthen its symbolic/formal proof. "
        "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
        "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def build_halving_refinement_prompt(
    proposal_id: str,
    title: str,
    round_number: int,
    survivors_target: int,
    checkpoint_bb_json: str,
) -> str:
    """Build user prompt for an escalating-fidelity Sequential Halving refinement round."""
    fidelity = (
        "SymPy dimensional & asymptotic stress-test"
        if round_number == 1
        else "deep multi-prover (SymPy + Cadabra2 + Lean 4) formalization & critique resolution"
    )
    return (
        f"Checkpointed Blackboard: {checkpoint_bb_json}\n"
        f"Sequential Halving Round {round_number} (advancing top {survivors_target}) — "
        f"Target {proposal_id}: {title}\n"
        f"Focus ({fidelity}): tighten derivations, address open objections, and eliminate any "
        "sign, dimensional, or limiting-case flaws so this branch survives elimination. "
        "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
        "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )
