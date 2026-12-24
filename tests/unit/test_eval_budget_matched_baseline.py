"""Unit tests for the budget-matched single-model baseline arm and standalone ablation harness guards."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest

from backend.evals.baseline import run_single_model_baseline
from backend.evals.cases import get_eval_case
from backend.evals.runner import DEFAULT_ARMS, get_eval_arm
from backend.llm_provider import BudgetedLLMClient
from backend.schemas import LLMConfig

ROOT = Path(__file__).resolve().parents[2]


def _load_ablation_harness() -> Any:
    spec = importlib.util.spec_from_file_location(
        "vpi_ablation_harness", ROOT / "benchmarks" / "ablation_harness.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.unit
@pytest.mark.asyncio
async def test_budget_matched_baseline_runs_multiple_candidates_and_selects_best(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "baseline_budget_matched" in DEFAULT_ARMS
    arm = get_eval_arm("baseline_budget_matched")
    arm.baseline_candidates = 2
    arm.max_repair_retries = 1
    arm.baseline_max_calls = 6

    case = get_eval_case("qcd_beta_2loop_caswell")
    call_idx = 0

    async def _fake_dispatch(
        self: BudgetedLLMClient,
        cfg: LLMConfig,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        nonlocal call_idx
        call_idx += 1
        # Candidate 1 fails SymPy, repair 1 also fails; Candidate 2 succeeds with exact Caswell-Jones formula.
        if call_idx <= 2:
            return (
                '{"title": "Bad attempt", "physical_regime": "QCD", "assumptions": ["SU(N_c)"], '
                '"steps": [{"step_number": 1, "statement": "Wrong", "latex": ""}], '
                '"limiting_cases": ["N_f=0"], "falsifiable_prediction": "p", '
                '"explanation": "still broken"}\n'
                "<<<BLOCK:core_ansatz_latex>>>\n\\beta_1 = 0\n<<<END_BLOCK:core_ansatz_latex>>>\n"
                "<<<BLOCK:sympy_code>>>\nimport sympy as sp\nassert False\n<<<END_BLOCK:sympy_code>>>\n"
                "<<<BLOCK:patched_sympy_code>>>\nimport sympy as sp\nassert False\n<<<END_BLOCK:patched_sympy_code>>>"
            )
        return (
            '{"title": "Caswell-Jones 2-Loop", "physical_regime": "SU(N_c) Yang-Mills", '
            '"assumptions": ["C_A = N_c", "C_F = (N_c^2 - 1)/(2 N_c)", "T_F = 1/2"], '
            '"steps": [{"step_number": 1, "statement": "Caswell-Jones", "latex": ""}], '
            '"limiting_cases": ["N_c=3, N_f=0 -> 102"], "falsifiable_prediction": "Banks-Zaks"}\n'
            "<<<BLOCK:core_ansatz_latex>>>\n"
            r"\beta_1(N_c, N_f) = \frac{34}{3} N_c^2 - \frac{10}{3} N_c N_f - \frac{N_c^2 - 1}{N_c} N_f"
            "\n<<<END_BLOCK:core_ansatz_latex>>>\n"
            "<<<BLOCK:sympy_code>>>\n"
            "import sympy as sp\n"
            "N_c, N_f = sp.symbols('N_c N_f', positive=True)\n"
            "C_A = N_c\n"
            "C_F = (N_c**2 - 1) / (2 * N_c)\n"
            "T_F = sp.Rational(1, 2)\n"
            "RESULT_EXPR = sp.Rational(34, 3) * C_A**2 - (sp.Rational(20, 3) * C_A + 4 * C_F) * T_F * N_f\n"
            "assert sp.simplify(RESULT_EXPR.subs({N_c: 3, N_f: 0}) - 102) == 0\n"
            "<<<END_BLOCK:sympy_code>>>"
        )

    monkeypatch.setattr(BudgetedLLMClient, "_dispatch_provider", _fake_dispatch)

    result = await run_single_model_baseline(
        case=case,
        arm=arm,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        max_usd_budget=2.0,
        timeout_seconds=10.0,
    )
    assert call_idx == 3  # cand1 + repair1 + cand2
    assert result.status == "COMPLETED"
    assert result.internal_verified is True
    assert result.ground_truth_passed is True
    assert result.symbolic_oracle_status == "PASSED"


@pytest.mark.unit
def test_ablation_harness_refuses_live_provider_without_explicit_paid_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("VPI_ALLOW_PAID_BENCHMARK", raising=False)
    harness = _load_ablation_harness()
    rc = harness.main(["--provider", "openai", "--model", "gpt-4o"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "DOLLAR-CONSUMING" in err
    assert "--confirm-paid-run" in err
