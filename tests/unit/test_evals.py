"""Unit tests for the VPI evaluation & ablation harness (pure logic, no subprocess/DB/HTTP)."""

from __future__ import annotations

import pytest

from backend.budget import BudgetGuard
from backend.evals import (
    DEFAULT_ARMS,
    EVAL_CASES,
    EvalArm,
    EvalReport,
    EvalRunResult,
    EvalSubmission,
    build_oracle_script,
    evaluate_criteria,
    get_eval_arm,
    get_eval_case,
    has_result_expr_assignment,
    list_eval_arms,
    list_eval_cases,
    render_markdown_report,
    strip_assertions,
    summarize_arm,
)
from backend.evals.__main__ import main as eval_cli_main
from backend.evals.__main__ import parse_args
from backend.llm_provider import BudgetedLLMClient
from backend.provers.sandbox import UnsafeVerificationCodeError, validate_verification_ast
from backend.schemas import LLMConfig


@pytest.mark.unit
def test_eval_cases_registry_is_well_formed_and_ast_valid() -> None:
    assert len(EVAL_CASES) == 15
    seen_ids: set[str] = set()
    for cid, case in EVAL_CASES.items():
        assert case.case_id == cid
        assert cid not in seen_ids
        seen_ids.add(cid)
        if case.tier != "tier3_numeric":
            assert case.expected_symbols
        assert "RESULT_EXPR" in case.full_problem_prompt()
        validate_verification_ast(case.oracle_sympy_code, require_assertion=True)
        smoke_code = str(case.smoke_payload.get("sympy_code") or "")
        assert has_result_expr_assignment(smoke_code), f"{cid} smoke_payload missing RESULT_EXPR"
        validate_verification_ast(smoke_code, require_assertion=True)

    with pytest.raises(KeyError, match="Unknown eval case"):
        get_eval_case("nonexistent_case")

    assert len(list_eval_cases(["casimir_plates_3d", "yang_mills_beta_1loop"])) == 2
    assert len(list_eval_cases(tier="foundational")) == 6
    assert len(list_eval_cases(tier="hard")) == 9
    assert len(list_eval_cases(tier="tier3_numeric")) == 3


@pytest.mark.unit
def test_assertion_stripping_and_oracle_script_assembly() -> None:
    candidate = (
        "import sympy as sp\n"
        "a = sp.Symbol('a', positive=True)\n"
        "RESULT_EXPR = -sp.pi**2 / (720 * a**3)\n"
        "if True:\n"
        "    assert 1 == 2\n"
        "assert RESULT_EXPR == RESULT_EXPR\n"
    )
    assert has_result_expr_assignment(candidate) is True
    stripped = strip_assertions(candidate)
    assert "assert" not in stripped
    assert "RESULT_EXPR" in stripped

    case = get_eval_case("casimir_plates_3d")
    combined = build_oracle_script(candidate, case.oracle_sympy_code)
    assert "# --- INDEPENDENT GROUND-TRUTH ORACLE ---" in combined
    assert "ORACLE_PASS" in combined
    validate_verification_ast(combined, require_assertion=True)

    assert has_result_expr_assignment("import sympy as sp\nx = sp.Symbol('x')\n") is False
    assert has_result_expr_assignment("") is False

    with pytest.raises(UnsafeVerificationCodeError):
        build_oracle_script(
            "import os\nRESULT_EXPR = 1\n",
            case.oracle_sympy_code,
        )


@pytest.mark.unit
def test_evaluate_criteria_catches_blueprint_bleed() -> None:
    case = get_eval_case("casimir_plates_3d")
    clean = EvalSubmission(
        title="Casimir Energy",
        core_ansatz_latex=r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
        steps_text="We apply zeta regularization with zeta(-3) = 1/120.",
    )
    res_clean = evaluate_criteria(case, clean)
    assert all(r.passed for r in res_clean)

    contaminated = EvalSubmission(
        title="Casimir Energy",
        report_markdown="This resembles the Douglas-Shenker k-string formula.",
    )
    res_bad = evaluate_criteria(case, contaminated)
    bleed = next(r for r in res_bad if r.name == "no_blueprint_bleed")
    assert bleed.required is True
    assert bleed.passed is False


@pytest.mark.unit
def test_summarize_arm_metrics_and_false_positive_math() -> None:
    arm = get_eval_arm("vpi_mcts")
    runs = [
        EvalRunResult(
            case_id="c1",
            arm_name=arm.name,
            mode="vpi",
            search_mode="mcts",
            decorrelation_preset="uniform",
            provider="openai",
            model="gpt-4o",
            is_live_run=True,
            status="COMPLETED",
            ground_truth_passed=True,
            symbolic_oracle_status="PASSED",
            criteria_score=1.0,
            internal_verified=True,
            false_positive=False,
            fallback_count=0,
            total_calls=12,
            prompt_tokens=1000,
            completion_tokens=500,
            estimated_cost_usd=0.05,
            duration_seconds=2.0,
        ),
        EvalRunResult(
            case_id="c2",
            arm_name=arm.name,
            mode="vpi",
            search_mode="mcts",
            decorrelation_preset="uniform",
            provider="openai",
            model="gpt-4o",
            is_live_run=True,
            status="COMPLETED",
            ground_truth_passed=False,
            symbolic_oracle_status="FAILED",
            criteria_score=0.25,
            internal_verified=True,
            false_positive=True,
            fallback_count=1,
            total_calls=14,
            prompt_tokens=1200,
            completion_tokens=600,
            estimated_cost_usd=0.05,
            duration_seconds=3.0,
        ),
    ]
    summary = summarize_arm(arm, runs)
    assert summary.cases_total == 2
    assert summary.ground_truth_pass_count == 1
    assert summary.ground_truth_pass_rate == 0.5
    assert summary.internal_verified_count == 2
    assert summary.internal_verified_rate == 1.0
    assert summary.false_positive_count == 1
    assert summary.false_positive_rate == 0.5
    assert summary.unverified_oracle_gap == 0.5
    assert summary.total_fallbacks == 1
    assert summary.mean_calls == 13.0
    assert summary.total_tokens == 3300
    assert summary.total_cost_usd == 0.1
    assert summary.passes_per_usd == 10.0
    assert summary.pass_rate_per_usd == 5.0

    # Zero-cost runs return None for per-USD ratios rather than dividing by zero.
    zero_cost_runs = [r.model_copy(update={"estimated_cost_usd": 0.0}) for r in runs]
    zero_summary = summarize_arm(arm, zero_cost_runs)
    assert zero_summary.passes_per_usd is None
    assert zero_summary.pass_rate_per_usd is None


@pytest.mark.unit
def test_render_markdown_report_flags_dry_run_and_false_positives() -> None:
    base_arm = get_eval_arm("baseline_single")
    vpi_arm = get_eval_arm("vpi_mcts")
    runs = [
        EvalRunResult(
            case_id="casimir_plates_3d",
            arm_name="baseline_single",
            mode="baseline",
            search_mode="single_model",
            decorrelation_preset="uniform",
            provider="openai",
            model="gpt-4o",
            is_live_run=True,
            status="COMPLETED",
            ground_truth_passed=False,
            symbolic_oracle_status="FAILED",
            symbolic_oracle_detail="Casimir mismatch: -pi**2/(360*a**3)",
            criteria_score=0.33,
            internal_verified=True,
            false_positive=True,
            total_calls=1,
            estimated_cost_usd=0.01,
            duration_seconds=0.5,
        ),
        EvalRunResult(
            case_id="casimir_plates_3d",
            arm_name="vpi_mcts",
            mode="vpi",
            search_mode="mcts",
            decorrelation_preset="uniform",
            provider="openai",
            model="gpt-4o",
            is_live_run=True,
            status="COMPLETED",
            ground_truth_passed=True,
            symbolic_oracle_status="PASSED",
            criteria_score=1.0,
            internal_verified=True,
            false_positive=False,
            total_calls=10,
            estimated_cost_usd=0.05,
            duration_seconds=4.0,
        ),
    ]
    report = EvalReport(
        is_live_run=True,
        provider="openai",
        model="gpt-4o",
        allow_arxiv=False,
        case_ids=["casimir_plates_3d"],
        arm_names=["baseline_single", "vpi_mcts"],
        arm_summaries=[
            summarize_arm(base_arm, [runs[0]]),
            summarize_arm(vpi_arm, [runs[1]]),
        ],
        runs=runs,
    )
    md = render_markdown_report(report)
    assert "Warning (Synthetic Dry-Run)" not in md
    assert "Delta vs `baseline_single`" in md
    assert "| `casimir_plates_3d` | FP | PASS |" in md
    assert "FALSE POSITIVE" in md

    dry_report = report.model_copy(update={"is_live_run": False, "provider": "benchmark"})
    dry_md = render_markdown_report(dry_report)
    assert "Warning (Synthetic Dry-Run)" in dry_md


@pytest.mark.unit
def test_cli_arg_parsing_and_arm_registry(capsys: pytest.CaptureFixture[str]) -> None:
    args = parse_args(
        [
            "--cases",
            "casimir_plates_3d,page_curve_turnover",
            "--arms",
            "baseline_single,vpi_beam",
            "--provider",
            "openai_compatible",
            "--model",
            "custom-model",
            "--budget-per-agent",
            "8",
            "--max-usd-per-run",
            "1.5",
        ]
    )
    assert args.cases == "casimir_plates_3d,page_curve_turnover"
    assert args.arms == "baseline_single,vpi_beam"
    assert args.provider == "openai_compatible"
    assert args.budget_per_agent == 8
    assert args.max_usd_per_run == 1.5

    assert eval_cli_main(["--list-cases"]) == 0
    assert "casimir_plates_3d" in capsys.readouterr().out

    assert eval_cli_main(["--list-arms"]) == 0
    assert "vpi_halving" in capsys.readouterr().out

    assert eval_cli_main(["--cases", "no_such_case"]) == 2
    assert "Unknown eval case" in capsys.readouterr().err

    assert len(list_eval_arms()) == 5
    assert isinstance(DEFAULT_ARMS["baseline_single"], EvalArm)
    with pytest.raises(KeyError, match="Unknown eval arm"):
        get_eval_arm("unknown_arm")


@pytest.mark.unit
def test_openai_compatible_is_treated_as_live_provider() -> None:
    guard = BudgetGuard(agent_ids=["theorist"], max_calls_per_agent=6)
    client = BudgetedLLMClient(
        config=LLMConfig(
            provider="openai_compatible",
            model="local-llm",
            base_url="https://proxy.example.com/v1",
        ),
        budget_guard=guard,
        agent_ids=["theorist"],
    )
    assert client.is_live_for_agent("theorist") is True
    assert client.is_live_provider is True
