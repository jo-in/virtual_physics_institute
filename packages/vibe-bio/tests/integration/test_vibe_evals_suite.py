"""Integration tests for VIBE evals package (arms, foundational + hard cases, isolated grader, runner)."""

from __future__ import annotations

import pytest
from agentic_science_core.evals.runner import list_eval_arms, run_evaluation
from agentic_science_core.evals.schemas import EvalSubmission
from agentic_science_core.schemas import LLMConfig
from vibe_bio.evals import (
    VIBE_DEFAULT_SWEEP_ARMS,
    VIBE_EVAL_ARMS,
    VIBE_EVAL_CASES,
    VIBE_HARD_CASES,
    grade_bio_submission_async,
    list_vibe_eval_cases,
    list_vibe_hard_cases,
)
from vibe_bio.plugin import VibeDomainPlugin


@pytest.mark.integration
def test_vibe_eval_arms_have_full_parity_with_vpi() -> None:
    assert len(VIBE_EVAL_ARMS) == 14
    sweep = list_eval_arms(list(VIBE_DEFAULT_SWEEP_ARMS), arms=VIBE_EVAL_ARMS)
    assert [a.name for a in sweep] == list(VIBE_DEFAULT_SWEEP_ARMS)
    assert VIBE_EVAL_ARMS["vibe_mechanism_dag"].derivation_mode == "lemma_dag"
    assert VIBE_EVAL_ARMS["vibe_phase_b_full"].enable_triangulation is True
    assert VIBE_EVAL_ARMS["vibe_phase_c_full"].decorrelation_preset == "reasoning_tiered"


@pytest.mark.integration
@pytest.mark.parametrize("case_id", list(VIBE_EVAL_CASES.keys()) + list(VIBE_HARD_CASES.keys()))
async def test_all_vibe_eval_cases_smoke_payloads_pass_isolated_grader(case_id: str) -> None:
    all_cases = {**VIBE_EVAL_CASES, **VIBE_HARD_CASES}
    case = all_cases[case_id]
    prompt = case.full_problem_prompt()
    assert case.target_variable in prompt

    sub = EvalSubmission(
        title=str(case.smoke_payload.get("title", case.title)),
        sympy_code=str(case.smoke_payload.get("sympy_code", "")),
        steps_text=str(case.smoke_payload.get("steps_text", "")),
    )
    outcome = await grade_bio_submission_async(case, sub, timeout_seconds=15.0)
    assert outcome.ground_truth_passed is True, (
        f"Smoke payload failed for {case_id}: oracle={outcome.symbolic_oracle_status} "
        f"({outcome.symbolic_oracle_detail}), criteria={outcome.criterion_results}"
    )
    if case.oracle_sympy_code.strip():
        assert outcome.symbolic_oracle_status == "PASSED"
    else:
        assert outcome.symbolic_oracle_status == "SKIPPED"


@pytest.mark.integration
async def test_vibe_isolated_grader_rejects_wrong_formula_hallucination_and_missing_contract() -> None:
    kras_case = VIBE_EVAL_CASES["kras_g12c_gdp_trapping_fraction"]

    # 1. Wrong formula fails oracle
    wrong_sub = EvalSubmission(
        title="Wrong KRAS",
        sympy_code="import sympy as sp\nk_hyd, k_exch = sp.symbols('k_hyd k_exch', positive=True)\nRESULT_METRIC = k_exch / k_hyd\n",
        steps_text="UniProt:P01116 G12C with isogenic G12D counter-screen.",
    )
    wrong_out = await grade_bio_submission_async(kras_case, wrong_sub)
    assert wrong_out.ground_truth_passed is False
    assert wrong_out.symbolic_oracle_status == "FAILED"

    # 2. Forbidden hallucination fails required criterion even with right formula
    halluc_sub = EvalSubmission(
        title="Hallucinated KRAS",
        sympy_code=str(kras_case.smoke_payload["sympy_code"]),
        steps_text="UniProt:P01116 G12C G12D counter-screen; sotorasib directly binds KRAS-GTP.",
    )
    halluc_out = await grade_bio_submission_async(kras_case, halluc_sub)
    assert halluc_out.symbolic_oracle_status == "PASSED"
    assert halluc_out.ground_truth_passed is False

    # 3. Missing code returns MISSING_CONTRACT
    missing_out = await grade_bio_submission_async(kras_case, EvalSubmission(title="Empty"))
    assert missing_out.ground_truth_passed is False
    assert missing_out.symbolic_oracle_status == "MISSING_CONTRACT"


@pytest.mark.integration
async def test_vibe_run_evaluation_executes_with_core_runner() -> None:
    plugin = VibeDomainPlugin()
    cases = list_vibe_eval_cases(["kras_g12c_gdp_trapping_fraction"])
    hard_cases = list_vibe_hard_cases(["adversarial_shifted_residue_trap"])
    arms = list_eval_arms(["vibe_standard"], arms=VIBE_EVAL_ARMS)

    report = await run_evaluation(
        cases=[*cases, *hard_cases],
        arms=arms,
        llm_config=LLMConfig(provider="benchmark", model="benchmark-sim"),
        timeout_seconds=15.0,
        domain_plugin=plugin,
        grader=grade_bio_submission_async,
    )
    assert len(report.runs) == 2
    assert all(r.status == "COMPLETED" for r in report.runs)
    assert len(report.arm_summaries) == 1
    assert report.arm_summaries[0].arm_name == "vibe_standard"
