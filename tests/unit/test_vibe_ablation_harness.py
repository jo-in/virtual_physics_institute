"""Unit tests for benchmarks/vibe_ablation_harness.py (paid-run gates, budget ceiling, CLI)."""

from __future__ import annotations

from typing import Any

import pytest
from agentic_science_core.evals.schemas import EvalRunResult
from agentic_science_core.schemas import LLMConfig

from benchmarks import vibe_ablation_harness


@pytest.mark.unit
@pytest.mark.parametrize("provider", ["anthropic", "openai", "gemini", "deepseek", "ollama"])
def test_vibe_ablation_harness_refuses_live_provider_without_paid_confirmation(
    provider: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for env_var in (
        "VIBE_ALLOW_PAID_BENCHMARK",
        "ASC_ALLOW_PAID_BENCHMARK",
        "VPI_ALLOW_PAID_BENCHMARK",
    ):
        monkeypatch.delenv(env_var, raising=False)

    rc = vibe_ablation_harness.main(["--provider", provider])
    assert rc == 2
    err = capsys.readouterr().err
    assert "REFUSED" in err
    assert "--confirm-paid-run" in err


@pytest.mark.unit
def test_vibe_ablation_harness_rejects_invalid_numeric_budgets_and_dedups_csv() -> None:
    assert vibe_ablation_harness.main(["--provider", "benchmark", "--max-usd-total", "nan"]) == 2
    assert vibe_ablation_harness.main(["--provider", "benchmark", "--max-usd-total", "inf"]) == 2
    assert vibe_ablation_harness.main(["--provider", "benchmark", "--max-usd-total", "0"]) == 2
    assert vibe_ablation_harness.main(["--provider", "benchmark", "--max-usd-per-run", "nan"]) == 2
    assert vibe_ablation_harness.main(["--provider", "benchmark", "--timeout-seconds", "-1"]) == 2
    assert vibe_ablation_harness._split_csv("a, b, a, c, b") == ["a", "b", "c"]


@pytest.mark.unit
def test_vibe_ablation_harness_list_arms_and_cases(capsys: pytest.CaptureFixture[str]) -> None:
    assert vibe_ablation_harness.main(["--list-arms"]) == 0
    arms_out = capsys.readouterr().out
    assert "baseline_budget_matched" in arms_out
    assert "vibe_mcts" in arms_out
    assert "vibe_phase_c_full" in arms_out

    assert vibe_ablation_harness.main(["--list-cases"]) == 0
    cases_out = capsys.readouterr().out
    assert "kras_g12c_3state_ode" in cases_out
    assert "ecoli_hill_feedback_pep_ode" in cases_out
    assert "calibration_confounded_false_positive_rejection" in cases_out


@pytest.mark.unit
def test_vibe_ablation_harness_suite_resolution() -> None:
    default_cases = vibe_ablation_harness.list_vibe_cases()
    assert [c.case_id for c in default_cases] == list(vibe_ablation_harness.DEFAULT_VIBE_CASES)

    foundational = vibe_ablation_harness.list_vibe_cases(suite="foundational")
    hard = vibe_ablation_harness.list_vibe_cases(suite="hard")
    calibration = vibe_ablation_harness.list_vibe_cases(suite="calibration")
    all_cases = vibe_ablation_harness.list_vibe_cases(suite="all")
    assert len(all_cases) == len(foundational) + len(hard) + len(calibration)

    with pytest.raises(KeyError, match="Unknown VIBE eval case"):
        vibe_ablation_harness.list_vibe_cases(["nonexistent_case_id"])


@pytest.mark.unit
async def test_vibe_ablation_harness_enforces_cumulative_usd_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str, float | None]] = []

    async def _fake_baseline(
        *,
        case: Any,
        arm: Any,
        llm_config: LLMConfig,
        max_usd_budget: float | None = None,
        **_kwargs: Any,
    ) -> EvalRunResult:
        calls.append((arm.name, case.case_id, max_usd_budget))
        return EvalRunResult(
            case_id=case.case_id,
            arm_name=arm.name,
            mode="baseline",
            search_mode="single_model",
            decorrelation_preset=arm.decorrelation_preset,
            provider=llm_config.provider,
            model=llm_config.effective_model(),
            is_live_run=True,
            status="COMPLETED",
            ground_truth_passed=True,
            symbolic_oracle_status="PASSED",
            estimated_cost_usd=1.25,
            total_calls=3,
        )

    monkeypatch.setattr(vibe_ablation_harness, "run_single_model_baseline", _fake_baseline)

    cases = vibe_ablation_harness.list_vibe_cases()
    arms = [vibe_ablation_harness.DEFAULT_ARMS["baseline_single"]]
    report, budget_halted = await vibe_ablation_harness.run_budgeted_ablation(
        cases=cases,
        arms=arms,
        llm_config=LLMConfig(provider="anthropic", model="claude-sonnet-5-6"),
        max_usd_total=1.0,
    )

    assert budget_halted is True
    assert len(calls) == 1
    assert len(report.runs) == 2
    assert report.runs[0].status == "COMPLETED"
    assert report.runs[1].status == "FAILED"
    assert report.runs[1].error.startswith("Aborted: cumulative sweep USD ceiling ($1.00)")

    verdict = vibe_ablation_harness.render_value_add_table(report)
    assert "Multi-Agent VIBE Value-Add Verdict" in verdict
    assert "| 1 |" in verdict
