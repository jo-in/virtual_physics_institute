"""Prompt construction helpers for VPI deliberation phases and MCTS branches."""

from __future__ import annotations

import json
from typing import Any

from ..schemas import ArxivPaper, Proposal

NO_FORMAT_INSTRUCTION = (
    "In generated verification scripts, do not use .format() or format(); "
    "use f-strings or explicit string concatenation instead."
)

FIRST_PRINCIPLES_SCRIPT_INSTRUCTION = (
    "Compute all intermediate quantities (such as matrix elements, operator products, "
    "integrals, derivatives, series coefficients, or eigenvalues) from the primitive "
    "definitions in the problem statement (for example, by constructing ladder operators "
    "or Fock-space matrices, evaluating explicit integrals, or solving governing equations) "
    "rather than typing hand-derived intermediate values into the script. "
    "Print key intermediate values and the final expression to stdout so referees can "
    "cross-check every stated intermediate quantity in the derivation against the script."
)


def scratchpad_instruction(max_turns: int) -> str:
    """Return optional Compute Lab scratchpad instructions when `max_turns > 0`."""
    if max_turns <= 0:
        return ""
    return (
        f"\nOptional Compute Lab Scratchpad (up to {max_turns} exploratory turns): "
        "Before committing your final proposal JSON, you may run exploratory Python calculations "
        "using `sympy`, `numpy`, `scipy` (no `scipy.io`/`scipy.datasets`), or `mpmath` by setting "
        '`"action": "compute"`, `"note": "<what you are computing>"`, and `"code": "<python with print(...)>"` '
        "(leaving proposal fields empty). You will receive exact sandbox stdout/stderr and can iterate; "
        'when ready to submit your final proposal, set `"action": "proposal"` and populate all proposal fields.'
    )


def build_phase1_proposal_prompt(
    problem: str,
    directives: list[str],
    papers: list[ArxivPaper],
    *,
    max_scratchpad_turns: int = 0,
    constraint_spec_contract: str = "",
    methodology_instruction: str = "",
    literature_grounding: str = "",
    domain_instructions: str = "",
) -> str:
    """Build user prompt for isolated Phase-1 ansatz brainstorming."""
    arxiv_constraints = [f"{p.arxiv_id}: {p.constraint_text}" for p in papers]
    lit_block = f"\n{literature_grounding}" if literature_grounding else ""
    spec_block = f"\n{constraint_spec_contract}" if constraint_spec_contract else ""
    method_block = f"\n{methodology_instruction}" if methodology_instruction else ""
    domain_block = f"\n{domain_instructions}" if domain_instructions else ""
    propose_line = (
        "Propose an independent derivation/hypothesis graph in JSON with keys: "
        if domain_instructions
        else "Propose an independent physics derivation graph in JSON with keys: "
    )
    return (
        f"Problem: {problem}\n"
        f"Chair Directives: {directives}\n"
        f"arXiv Constraints: {arxiv_constraints}\n"
        f"{propose_line}"
        "title, physical_regime, assumptions (list[str]), core_ansatz_latex, "
        "steps (list[{step_number, statement, latex}]), limiting_cases (list[str]), "
        "falsifiable_prediction, sympy_code, cadabra_code (optional), lean4_code (optional).\n"
        f"{NO_FORMAT_INSTRUCTION}\n"
        f"{FIRST_PRINCIPLES_SCRIPT_INSTRUCTION}"
        f"{domain_block}"
        f"{lit_block}"
        f"{spec_block}"
        f"{method_block}"
        f"{scratchpad_instruction(max_scratchpad_turns)}"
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
        f"{NO_FORMAT_INSTRUCTION}\n"
        f"{FIRST_PRINCIPLES_SCRIPT_INSTRUCTION}"
    )


def build_phase2_audit_prompt(
    audit_digest: list[dict[str, Any]],
    *,
    literature_grounding: str = "",
) -> str:
    """Build user prompt for referee verification audit & independent adversarial checks in Compute Lab."""
    lit_block = f"\n{literature_grounding}\n" if literature_grounding else "\n"
    return (
        f"Verification Digest: {json.dumps(audit_digest)}"
        f"{lit_block}"
        "Inspect every proposal's core_ansatz_latex, steps, sympy_code, stdout, trust_level, "
        "verification_warnings, and prover outputs for dimensional slips, sign/prefactor errors, "
        "broken symmetries, tautological assertions, or scripts uncoupled from the claimed ansatz. "
        "Specifically: (1) compare every intermediate expression, coefficient, or matrix element "
        "stated in the derivation steps against the script code and printed stdout, flagging any "
        "mismatch; and (2) check whether sympy_code derives intermediate quantities from the "
        "primitive definitions in the problem statement rather than hardcoding hand-derived "
        "intermediate values and asserting them against hardcoded expected formulas. "
        "Note that UNAVAILABLE status means the check did not run due to infrastructure outage "
        "and must not produce fatal_flags.\n"
        "Return JSON: {\n"
        "  fatal_flags: list[str],\n"
        "  summary: str,\n"
        "  suspicious_proposal_ids: list[str] (optional; VERIFIED proposals whose self-check is weak/uncoupled "
        "or hardcodes hand-derived intermediate values instead of computing them from primitives),\n"
        "  script_assessments: list[{target_proposal_id, tests_claim (bool), rationale}] "
        "(REQUIRED for every proposal; set tests_claim=false if the script checks an unrelated identity "
        "such as (a+b)^2, hardcodes hand-derived intermediate values instead of deriving them from primitives, "
        "contradicts stated intermediate steps, or fails to verify the proposal's core physical claim),\n"
        "  adversarial_checks: list[{target_proposal_id, rationale, sympy_code}] "
        "(optional; independent SymPy scripts with non-trivial asserts testing a VERIFIED proposal's "
        "claimed formula, limits, or symmetries)\n"
        "}.\n"
        f"{NO_FORMAT_INSTRUCTION}\n"
        f"{FIRST_PRINCIPLES_SCRIPT_INSTRUCTION}"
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
    *,
    rubric_axes: list[Any] | None = None,
) -> str:
    """Build user prompt for Phase-4 multi-axis rubric scoring."""
    if rubric_axes:
        axis_ids = [str(ax.axis_id) for ax in rubric_axes]
        axis_lines = "\n".join(
            f"- {ax.axis_id} ({ax.label}): {ax.description}" for ax in rubric_axes
        )
        keys_str = ", ".join(axis_ids)
        return (
            f"Compressed Blackboard: {compressed_blackboard}\n"
            f"Score ONLY these non-self proposals: {[p.proposal_id for p in eligible_targets]}.\n"
            f"Rubric Axes (score each 0..10):\n{axis_lines}\n"
            f"Return JSON: {{ballots: [{{target_proposal_id, {keys_str}, rationale}}]}}"
        )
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
    *,
    max_scratchpad_turns: int = 0,
    constraint_spec_contract: str = "",
    domain_instructions: str = "",
) -> str:
    """Build user prompt for expanding a child MCTS checkpoint."""
    spec_block = f"\n{constraint_spec_contract}" if constraint_spec_contract else ""
    domain_block = f"\n{domain_instructions}" if domain_instructions else ""
    expand_line = (
        "Expand a refined derivation/hypothesis resolving open critiques. "
        if domain_instructions
        else "Expand a refined physics derivation resolving open critiques. "
    )
    return (
        f"Checkpointed Blackboard ({node_id}): {checkpoint_bb_json}\n"
        f"Parent Branch: {branch_label}\n"
        f"{expand_line}"
        "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
        "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
        f"{NO_FORMAT_INSTRUCTION}\n"
        f"{FIRST_PRINCIPLES_SCRIPT_INSTRUCTION}"
        f"{domain_block}"
        f"{spec_block}"
        f"{scratchpad_instruction(max_scratchpad_turns)}"
    )


def build_mcts_fork_prompt(
    parent_node_id: str,
    checkpoint_bb_json: str,
    directive_note: str,
    *,
    max_scratchpad_turns: int = 0,
    constraint_spec_contract: str = "",
    domain_instructions: str = "",
) -> str:
    """Build user prompt for manually forking an MCTS checkpoint."""
    spec_block = f"\n{constraint_spec_contract}" if constraint_spec_contract else ""
    domain_block = f"\n{domain_instructions}" if domain_instructions else ""
    return (
        f"Restored Checkpoint ({parent_node_id}): {checkpoint_bb_json}\n"
        f"Fork Directive: {directive_note}\n"
        "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
        "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
        f"{NO_FORMAT_INSTRUCTION}\n"
        f"{FIRST_PRINCIPLES_SCRIPT_INSTRUCTION}"
        f"{domain_block}"
        f"{spec_block}"
        f"{scratchpad_instruction(max_scratchpad_turns)}"
    )


def build_beam_expansion_prompt(
    parent_proposal_id: str,
    parent_title: str,
    depth: int,
    beam_width: int,
    checkpoint_bb_json: str,
    sibling_summaries: list[str],
    *,
    max_scratchpad_turns: int = 0,
    constraint_spec_contract: str = "",
    domain_instructions: str = "",
) -> str:
    """Build user prompt for expanding a surviving branch in verifier-guided Beam Search."""
    siblings_note = (
        f"Competing Beam Branches (differentiate your refinement from these): {sibling_summaries}\n"
        if sibling_summaries
        else ""
    )
    spec_block = f"\n{constraint_spec_contract}" if constraint_spec_contract else ""
    domain_block = f"\n{domain_instructions}" if domain_instructions else ""
    refine_line = (
        "Refine this derivation/hypothesis, resolve open critiques, and strengthen its executable verification. "
        if domain_instructions
        else "Refine this derivation, resolve open critiques, and strengthen its symbolic/formal proof. "
    )
    return (
        f"Checkpointed Blackboard: {checkpoint_bb_json}\n"
        f"Beam Depth {depth} (width={beam_width}) — Expanding {parent_proposal_id}: {parent_title}\n"
        f"{siblings_note}"
        f"{refine_line}"
        "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
        "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
        f"{NO_FORMAT_INSTRUCTION}\n"
        f"{FIRST_PRINCIPLES_SCRIPT_INSTRUCTION}"
        f"{domain_block}"
        f"{spec_block}"
        f"{scratchpad_instruction(max_scratchpad_turns)}"
    )


def build_halving_refinement_prompt(
    proposal_id: str,
    title: str,
    round_number: int,
    survivors_target: int,
    checkpoint_bb_json: str,
    *,
    max_scratchpad_turns: int = 0,
    constraint_spec_contract: str = "",
    domain_instructions: str = "",
) -> str:
    """Build user prompt for an escalating-fidelity Sequential Halving refinement round."""
    if domain_instructions:
        fidelity = (
            "quantitative & boundary stress-test"
            if round_number == 1
            else "deep domain verification & critique resolution"
        )
    else:
        fidelity = (
            "SymPy dimensional & asymptotic stress-test"
            if round_number == 1
            else "deep multi-prover (SymPy + Cadabra2 + Lean 4) formalization & critique resolution"
        )
    spec_block = f"\n{constraint_spec_contract}" if constraint_spec_contract else ""
    domain_block = f"\n{domain_instructions}" if domain_instructions else ""
    return (
        f"Checkpointed Blackboard: {checkpoint_bb_json}\n"
        f"Sequential Halving Round {round_number} (advancing top {survivors_target}) — "
        f"Target {proposal_id}: {title}\n"
        f"Focus ({fidelity}): tighten derivations, address open objections, and eliminate any "
        "sign, dimensional, or limiting-case flaws so this branch survives elimination. "
        "Return JSON: title, physical_regime, assumptions, core_ansatz_latex, steps, "
        "limiting_cases, falsifiable_prediction, sympy_code, cadabra_code, lean4_code.\n"
        f"{NO_FORMAT_INSTRUCTION}\n"
        f"{FIRST_PRINCIPLES_SCRIPT_INSTRUCTION}"
        f"{domain_block}"
        f"{spec_block}"
        f"{scratchpad_instruction(max_scratchpad_turns)}"
    )


def build_manuscript_lint_rewrite_prompt(
    title: str,
    draft_markdown: str,
    lint_issue_lines: list[str],
    verified_code: str,
    verified_stdout: str,
) -> str:
    """Build user prompt for a single targeted Phase-5 manuscript rewrite after lint rejection."""
    issues_block = "\n".join(f"- {line}" for line in lint_issue_lines)
    return (
        f"Title: {title}\n"
        "The drafted Part II technical manuscript was rejected by the pre-publication lint gate "
        "because it contains inline self-corrections, unresolved working, or hygiene defects:\n"
        f"{issues_block}\n\n"
        "Rewrite the manuscript cleanly so that:\n"
        "1. Every algebraic step, intermediate expression, coefficient, and matrix element is "
        "internally consistent and matches the verified script and its printed stdout below.\n"
        "2. All inline self-corrections, backtracking (e.g. 'Wait, ...', 'Actually, let us re-compute'), "
        "unresolved working, literal \\uXXXX escapes, bare LaTeX commands outside math delimiters, "
        "and duplicated words are completely removed.\n"
        "3. Do NOT re-type or duplicate the SymPy verification script inside the paper body; "
        "reference the Verification Appendix instead.\n"
        "4. The manuscript reads as a polished, publication-ready paper (include a References "
        "section if you cite prior papers by author and year).\n\n"
        f"Verified Script:\n```python\n{verified_code[:2500]}\n```\n\n"
        f"Verified Script Stdout:\n```text\n{verified_stdout[:1200]}\n```\n\n"
        f"Draft Manuscript to Clean Up:\n{draft_markdown[:20000]}\n\n"
        "Return JSON: {title, technical_paper_markdown}"
    )
