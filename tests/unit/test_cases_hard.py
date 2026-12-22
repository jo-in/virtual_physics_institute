"""Unit tests for the WS-6 3-tier hard physics benchmark ladder (`backend/evals/cases_hard.py`)."""

from __future__ import annotations

from collections import Counter

import pytest

from backend.evals.cases_hard import HARD_EVAL_CASES
from backend.evals.grader import has_result_expr_assignment
from backend.provers.sandbox import validate_verification_ast


@pytest.mark.unit
def test_hard_eval_cases_count_and_tier_balance() -> None:
    """HARD_EVAL_CASES defines 9 unique cases balanced 3-per-tier across the 3 hard tiers."""
    assert len(HARD_EVAL_CASES) == 9

    case_ids = [case.case_id for case in HARD_EVAL_CASES.values()]
    assert len(set(case_ids)) == 9
    for key, case in HARD_EVAL_CASES.items():
        assert key == case.case_id

    tier_counts = Counter(case.tier for case in HARD_EVAL_CASES.values())
    assert tier_counts == {
        "tier1_quals": 3,
        "tier2_arxiv": 3,
        "tier3_numeric": 3,
    }


@pytest.mark.unit
def test_hard_eval_cases_difficulty_and_symbols_match_tiers() -> None:
    """Tier 1 is intermediate symbolic, Tier 2 is frontier symbolic, Tier 3 is frontier numeric."""
    for case in HARD_EVAL_CASES.values():
        if case.tier == "tier1_quals":
            assert case.difficulty == "intermediate"
            assert len(case.expected_symbols) >= 1
        elif case.tier == "tier2_arxiv":
            assert case.difficulty == "frontier"
            assert len(case.expected_symbols) >= 1
        elif case.tier == "tier3_numeric":
            assert case.difficulty == "frontier"
            assert case.expected_symbols == []
        else:
            pytest.fail(f"Unexpected tier {case.tier!r} for case {case.case_id!r}")

        prompt = case.full_problem_prompt()
        assert "RESULT_EXPR" in prompt


@pytest.mark.unit
def test_hard_eval_cases_oracles_and_smoke_payloads_pass_ast_validation() -> None:
    """Every oracle and smoke payload passes strict AST validation with assertions and RESULT_EXPR."""
    for case_id, case in HARD_EVAL_CASES.items():
        validate_verification_ast(case.oracle_sympy_code, require_assertion=True)
        assert 'print("ORACLE_PASS")' in case.oracle_sympy_code, (
            f"{case_id} oracle missing print(\"ORACLE_PASS\")"
        )

        smoke_code = case.smoke_payload.get("sympy_code", "")
        assert isinstance(smoke_code, str) and smoke_code.strip(), (
            f"{case_id} smoke_payload missing sympy_code"
        )
        validate_verification_ast(smoke_code, require_assertion=True)
        assert has_result_expr_assignment(smoke_code), (
            f"{case_id} smoke_payload sympy_code does not assign top-level RESULT_EXPR"
        )
