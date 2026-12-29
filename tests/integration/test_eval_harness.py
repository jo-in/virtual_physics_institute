"""Integration tests for the VPI evaluation harness: real sandbox oracles & mocked-LLM ablations."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.evals import (
    EVAL_CASES,
    EvalSubmission,
    get_eval_arm,
    get_eval_case,
    grade_submission,
    run_evaluation,
    run_single_model_baseline,
    write_eval_artifacts,
)
from backend.llm_provider import BudgetedLLMClient, _record_call_usage
from backend.provers.sympy_prover import run_sympy_check
from backend.schemas import LLMConfig

VALID_CASIMIR_SYMPY = (
    "import sympy as sp\n"
    "a = sp.Symbol('a', positive=True)\n"
    "RESULT_EXPR = -sp.pi**2 / (720 * a**3)\n"
    "assert sp.zeta(-3) == sp.Rational(1, 120)\n"
    "assert sp.simplify(-sp.diff(RESULT_EXPR, a) + sp.pi**2 / (240 * a**4)) == 0\n"
)

WRONG_SELF_CONSISTENT_CASIMIR_SYMPY = (
    "import sympy as sp\n"
    "a = sp.Symbol('a', positive=True)\n"
    "RESULT_EXPR = -sp.pi**2 / (360 * a**3)\n"
    # Self-consistent assertion on the WRONG formula (passes internal SymPy check!)
    "assert sp.simplify(sp.diff(RESULT_EXPR, a) - sp.pi**2 / (120 * a**4)) == 0\n"
)

BROKEN_CASIMIR_SYMPY = (
    "import sympy as sp\n"
    "a = sp.Symbol('a', positive=True)\n"
    "RESULT_EXPR = -sp.pi**2 / (360 * a**3)\n"
    "assert 1 == 2, 'wrong prefactor'\n"
)


def _casimir_json(title: str, sympy_code: str) -> str:
    return json.dumps(
        {
            "title": title,
            "physical_regime": "3+1D free EM field between parallel PEC plates",
            "assumptions": ["Perfectly conducting plates at separation a", "Natural units hbar=c=1"],
            "core_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Apply zeta regularization with zeta(-3) = 1/120.",
                    "latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                }
            ],
            "limiting_cases": ["E(a) -> 0 as a -> infinity"],
            "falsifiable_prediction": "Attractive pressure -pi^2 / (240 a^4).",
            "sympy_code": sympy_code,
        }
    )


@pytest.mark.integration
def test_all_six_benchmark_oracles_pass_reference_solutions_in_real_sandbox() -> None:
    for case in EVAL_CASES.values():
        smoke = case.smoke_payload
        steps_text = "\n".join(
            f"{s['statement']} {s['latex']}" for s in smoke.get("steps", [])
        )
        submission = EvalSubmission(
            title=str(smoke["title"]),
            core_ansatz_latex=str(smoke["core_ansatz_latex"]),
            sympy_code=str(smoke["sympy_code"]),
            steps_text=steps_text,
            limiting_cases=list(smoke.get("limiting_cases", [])),
            falsifiable_prediction=str(smoke.get("falsifiable_prediction", "")),
        )
        outcome = grade_submission(case, submission, timeout_seconds=5.0)
        assert outcome.symbolic_oracle_status == "PASSED", (
            f"{case.case_id} oracle failed: {outcome.symbolic_oracle_detail}"
        )
        assert outcome.ground_truth_passed is True, (
            f"{case.case_id} failed ground truth: {outcome.criterion_results}"
        )
        assert outcome.criteria_score == 1.0


@pytest.mark.integration
def test_oracle_normalizes_symbol_assumptions_and_catches_false_positives() -> None:
    case = get_eval_case("casimir_plates_3d")

    # 1. Unassumed symbol `sp.Symbol('a')` (no positive=True) must still match oracle's positive `a`.
    unassumed_submission = EvalSubmission(
        title="Casimir with unassumed symbol",
        steps_text="Using zeta(-3) = 1/120 regularization.",
        sympy_code=(
            "import sympy as sp\n"
            "a = sp.Symbol('a')\n"
            "RESULT_EXPR = -sp.Rational(1, 720) * sp.pi**2 * a**(-3)\n"
            "assert True\n"
        ),
    )
    ok_outcome = grade_submission(case, unassumed_submission)
    assert ok_outcome.symbolic_oracle_status == "PASSED"
    assert ok_outcome.ground_truth_passed is True

    # 2. Plausible WRONG prefactor with self-consistent assert: passes internal SymPy check,
    #    but independent oracle rejects it (false positive!).
    internal_chk = run_sympy_check(WRONG_SELF_CONSISTENT_CASIMIR_SYMPY)
    assert internal_chk.status == "VERIFIED"

    wrong_submission = EvalSubmission(
        title="Wrong Prefactor Casimir",
        steps_text="Using zeta regularization.",
        sympy_code=WRONG_SELF_CONSISTENT_CASIMIR_SYMPY,
    )
    wrong_outcome = grade_submission(case, wrong_submission)
    assert wrong_outcome.symbolic_oracle_status == "FAILED"
    assert wrong_outcome.ground_truth_passed is False

    # 3. Missing RESULT_EXPR contract.
    missing_outcome = grade_submission(
        case,
        EvalSubmission(sympy_code="import sympy as sp\nx = sp.Symbol('x')\nassert sp.simplify(x - x) == 0\n"),
    )
    assert missing_outcome.symbolic_oracle_status == "MISSING_CONTRACT"
    assert missing_outcome.ground_truth_passed is False

    # 4. Unsafe candidate code rejected by AST sandbox.
    unsafe_outcome = grade_submission(
        case,
        EvalSubmission(sympy_code="import os\nRESULT_EXPR = 1\n"),
    )
    assert unsafe_outcome.symbolic_oracle_status == "FAILED"
    assert unsafe_outcome.ground_truth_passed is False


@pytest.mark.asyncio
@pytest.mark.integration
async def test_mocked_live_ablation_sweep_and_artifact_export(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    case = get_eval_case("casimir_plates_3d")
    baseline_draft_calls = 0

    async def _fake_dispatch(
        self: BudgetedLLMClient,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        nonlocal baseline_draft_calls
        _record_call_usage((400, 200))

        # Single-model baseline prompt
        if "Respond with a single JSON object containing keys:" in user_prompt:
            baseline_draft_calls += 1
            if baseline_draft_calls == 1:
                # 1-shot baseline emits a self-consistent wrong prefactor -> false positive!
                return _casimir_json("1-Shot Wrong Prefactor", WRONG_SELF_CONSISTENT_CASIMIR_SYMPY)
            return _casimir_json("Initial Draft Needing Repair", BROKEN_CASIMIR_SYMPY)

        if "Your previous SymPy verification script failed." in user_prompt:
            return json.dumps(
                {
                    "explanation": "Fixed prefactor from 360 to 720 using zeta(-3)=1/120.",
                    "new_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                    "patched_sympy_code": VALID_CASIMIR_SYMPY,
                }
            )

        # VPI Phase 1 brainstorm
        if "Propose an independent physics derivation graph" in user_prompt:
            if "Theory Chair" in system_prompt:
                return _casimir_json("Theory Chair Initial Draft", BROKEN_CASIMIR_SYMPY)
            return _casimir_json("Verified Casimir Derivation", VALID_CASIMIR_SYMPY)

        # VPI Phase 2 self-repair
        if "Diagnose and repair broken symbolic/formal verification scripts" in system_prompt:
            return json.dumps(
                {
                    "explanation": "Corrected Casimir denominator to 720.",
                    "new_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                    "patched_sympy_code": VALID_CASIMIR_SYMPY,
                }
            )

        # VPI Phase 2 audit
        if user_prompt.startswith("Verification Digest:"):
            return json.dumps({"fatal_flags": [], "summary": "All Casimir checks verified."})

        # VPI Phase 3 critique / rebuttal
        if "Return JSON: {target_step_number, severity," in user_prompt:
            return json.dumps(
                {
                    "target_step_number": 1,
                    "severity": "MINOR",
                    "objection": "Confirm UV cutoff independence.",
                    "suggested_fix_latex": r"\zeta(-3) = 1/120",
                    "rebuttal": "Pending.",
                    "resolved": False,
                }
            )
        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            return json.dumps({"rebuttal": "UV cutoff cancels by Euler-Maclaurin.", "resolved": True})

        # VPI Phase 4 rubric ballot
        if "Score ONLY these non-self proposals:" in user_prompt:
            ballots = []
            for pid in ("P1", "P2", "P3", "P4", "P-MCTS-1", "P-MCTS-2", "P-BEAM-1", "P-BEAM-2", "P-HALV-1", "P-HALV-2"):
                if f"'{pid}'" in user_prompt:
                    ballots.append(
                        {
                            "target_proposal_id": pid,
                            "mathematical_consistency": 9.2,
                            "limiting_case_recovery": 9.0,
                            "empirical_compatibility": 9.0,
                            "falsifiability": 9.1,
                            "rationale": f"Verified Casimir derivation {pid}",
                        }
                    )
            return json.dumps({"ballots": ballots})

        # Search expansions (MCTS / Beam / Sequential Halving)
        if (
            "Checkpointed Blackboard" in user_prompt
            or "Beam Search" in user_prompt
            or "Sequential Halving" in user_prompt
            or "Refine proposal" in user_prompt
        ):
            return _casimir_json("Refined Casimir Derivation", VALID_CASIMIR_SYMPY)

        # Phase 5 report synthesis
        if "ASD-STE100" in user_prompt or "Simplified Technical English" in user_prompt:
            return json.dumps(
                {
                    "ste100_plain_english_markdown": (
                        "## Plain Report\n\nTwo parallel metal plates attract each other in vacuum."
                    )
                }
            )
        if "Technical Physics Paper" in user_prompt or "technical_paper_markdown" in user_prompt:
            return json.dumps(
                {
                    "technical_paper_markdown": (
                        "## Technical Paper\n\nUsing zeta regularization with zeta(-3) = 1/120, "
                        "the Casimir energy per unit area is $-\\pi^2 / (720 a^3)$."
                    )
                }
            )
        if "sign-off" in user_prompt.lower() or "signoff" in user_prompt.lower():
            return json.dumps({"approved": True, "caveats": []})

        return _casimir_json("Fallback Casimir Derivation", VALID_CASIMIR_SYMPY)

    monkeypatch.setattr(BudgetedLLMClient, "_dispatch_with_retry", _fake_dispatch)

    arms = [
        get_eval_arm("baseline_single"),
        get_eval_arm("baseline_retry"),
        get_eval_arm("vpi_standard"),
        get_eval_arm("vpi_mcts"),
        get_eval_arm("vpi_beam"),
        get_eval_arm("vpi_halving"),
    ]
    # Keep test runs fast with compact budgets
    for arm in arms:
        if arm.mode == "vpi":
            arm.mcts_rollouts = 1
            arm.beam_width = 2
            arm.max_generations = 1

    llm_cfg = LLMConfig(provider="openai", model="gpt-4o", api_key="sk-eval-test")
    report = await run_evaluation(
        cases=[case],
        arms=arms,
        llm_config=llm_cfg,
        allow_arxiv=False,
    )

    assert report.is_live_run is True
    assert report.allow_arxiv is False
    assert len(report.runs) == len(arms)

    by_arm = {r.arm_name: r for r in report.runs}
    # baseline_single emitted the self-consistent wrong prefactor -> false positive caught!
    assert by_arm["baseline_single"].status == "COMPLETED"
    assert by_arm["baseline_single"].internal_verified is True
    assert by_arm["baseline_single"].ground_truth_passed is False
    assert by_arm["baseline_single"].false_positive is True
    assert by_arm["baseline_single"].estimated_cost_usd > 0

    # baseline_retry and all 4 VPI search modes pass the independent oracle!
    for arm_name in ("baseline_retry", "vpi_standard", "vpi_mcts", "vpi_beam", "vpi_halving"):
        res = by_arm[arm_name]
        assert res.status == "COMPLETED", f"{arm_name} failed: {res.error}"
        assert res.ground_truth_passed is True, (
            f"{arm_name} oracle={res.symbolic_oracle_status} detail={res.symbolic_oracle_detail}"
        )
        assert res.false_positive is False
        assert res.total_calls >= 1
        assert res.prompt_tokens > 0
        assert res.completion_tokens > 0
        assert res.estimated_cost_usd > 0

    json_path, md_path = write_eval_artifacts(report, tmp_path)
    assert json_path.exists()
    assert md_path.exists()
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert len(loaded["arm_summaries"]) == len(arms)
    md_text = md_path.read_text(encoding="utf-8")
    assert "Delta vs `baseline_single`" in md_text
    assert "FALSE POSITIVE" in md_text


@pytest.mark.asyncio
@pytest.mark.integration
async def test_live_baseline_failure_does_not_credit_smoke_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = get_eval_case("casimir_plates_3d")
    arm = get_eval_arm("baseline_single")

    async def _always_fail(
        self: BudgetedLLMClient,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        raise RuntimeError("simulated provider outage")

    monkeypatch.setattr(BudgetedLLMClient, "_dispatch_with_retry", _always_fail)

    res = await run_single_model_baseline(
        case=case,
        arm=arm,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-eval-test"),
    )
    assert res.status == "FAILED"
    assert res.fallback_count == 1
    assert res.ground_truth_passed is False
    assert res.false_positive is False
