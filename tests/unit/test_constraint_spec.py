"""Unit tests for the Phase 0 Frozen Physics Constraint Spec module."""

from __future__ import annotations

import pytest

from backend.orchestrator.constraint_spec import (
    ConstraintCheckSpec,
    PhysicsConstraintSpec,
    _build_spec_preamble,
    _has_target_assignment,
    _strip_candidate_assertions,
    build_phase0_spec_prompt,
    evaluate_proposal_against_spec,
    parse_constraint_spec_payload,
)
from backend.provers.sandbox import validate_verification_ast
from backend.schemas import ArxivPaper, ProverCheckResult


@pytest.mark.unit
def test_prompt_contract_renders_conventions_target_symbols_and_checks() -> None:
    spec = PhysicsConstraintSpec(
        title="Schwarzschild Hawking Temperature",
        conventions={"units": "c = hbar = k_B = 1", "signature": "(-,+,+,+)"},
        target_quantity="T_H(M, G)",
        target_variable="RESULT_EXPR",
        expected_symbols=["M", "G"],
        symbol_assumptions={"M": "positive=True", "G": "positive=True"},
        checks=[
            ConstraintCheckSpec(
                name="mass_scaling",
                category="dimensional",
                description="Scales as 1/(G*M)",
                sympy_code="assert _osp.simplify(_osp.diff(RESULT_EXPR * M, M)) == 0",
                required=True,
            ),
            ConstraintCheckSpec(
                name="positivity",
                category="positivity_causality",
                description="Strictly positive for M, G > 0",
                sympy_code="assert RESULT_EXPR.subs({M: 1, G: 1}) > 0",
                required=False,
            ),
        ],
    )

    contract = spec.prompt_contract()
    assert "Schwarzschild Hawking Temperature" in contract
    assert "RESULT_EXPR" in contract
    assert "c = hbar = k_B = 1" in contract
    assert "M (positive=True)" in contract
    assert "G (positive=True)" in contract
    assert "[dimensional] mass_scaling (required)" in contract
    assert "[positivity_causality] positivity (optional)" in contract


@pytest.mark.unit
def test_build_phase0_spec_prompt_includes_contract_and_no_format() -> None:
    paper = ArxivPaper(
        arxiv_id="2401.00001",
        title="Test Paper",
        authors=["A. Physicist"],
        published="2024-01-01",
        primary_category="hep-th",
        summary="Summary text",
        key_constraint="Must vanish as g -> 0",
        url="https://arxiv.org/abs/2401.00001",
    )
    prompt = build_phase0_spec_prompt("Find E(g)", ["Check weak coupling"], [paper])
    assert "RESULT_EXPR" in prompt
    assert "expected_symbols" in prompt
    assert "symbol_assumptions" in prompt
    assert "2401.00001: Must vanish as g -> 0" in prompt
    assert ".format()" in prompt


@pytest.mark.unit
def test_parse_constraint_spec_payload_filters_unsafe_and_tautological_checks() -> None:
    payload = {
        "title": "Harmonic Oscillator Energy",
        "conventions": {"units": "natural", "": "ignored"},
        "target_quantity": "E_n",
        "expected_symbols": ["n", "omega", "123invalid", "class", "__dunder", "n"],
        "symbol_assumptions": {
            "n": "integer=True, nonnegative=True, malicious=exec()",
            "omega": "evil=True",
        },
        "checks": [
            {
                "name": "valid_ground_state",
                "category": "limit",
                "description": "Zero-point energy is omega/2",
                "sympy_code": "assert _osp.simplify(RESULT_EXPR.subs(n, 0) - omega / 2) == 0",
                "required": True,
            },
            {
                "name": "unsafe_os_import",
                "category": "limit",
                "sympy_code": "import os\nassert RESULT_EXPR == 1",
                "required": True,
            },
            {
                "name": "tautological_check",
                "category": "symmetry",
                "sympy_code": "assert x - x == 0",
                "required": True,
            },
            {
                "name": "missing_assertion",
                "category": "dimensional",
                "sympy_code": "y = RESULT_EXPR + 1",
                "required": False,
            },
        ],
    }

    spec = parse_constraint_spec_payload(payload, authored_by="theorist")
    assert spec is not None
    assert spec.frozen is True
    assert spec.authored_by == "theorist"
    assert spec.target_variable == "RESULT_EXPR"
    assert spec.conventions == {"units": "natural"}
    assert spec.expected_symbols == ["n", "omega"]
    assert spec.symbol_assumptions == {
        "n": "integer=True, nonnegative=True",
        "omega": "real=True",
    }
    assert len(spec.checks) == 1
    assert spec.checks[0].name == "valid_ground_state"


@pytest.mark.unit
def test_parse_constraint_spec_payload_returns_none_when_no_valid_checks_survive() -> None:
    payload = {
        "title": "Bad Spec",
        "expected_symbols": ["x"],
        "checks": [
            {"name": "unsafe", "sympy_code": "import os\nassert x > 0"},
            {"name": "tautology", "sympy_code": "assert x - x == 0"},
        ],
    }
    assert parse_constraint_spec_payload(payload) is None
    assert parse_constraint_spec_payload("not a dict") is None
    assert parse_constraint_spec_payload({"checks": []}) is None


@pytest.mark.unit
def test_build_spec_preamble_passes_ast_validator() -> None:
    spec = PhysicsConstraintSpec(
        title="Test Preamble",
        target_variable="RESULT_EXPR",
        expected_symbols=["x", "m", "hbar"],
        symbol_assumptions={
            "x": "real=True",
            "m": "positive=True",
            "hbar": "positive=True, real=True",
        },
        checks=[
            ConstraintCheckSpec(
                name="non_zero",
                sympy_code="assert RESULT_EXPR.subs(x, 1) != 0",
            )
        ],
    )
    preamble = _build_spec_preamble(spec)
    validate_verification_ast(preamble, require_assertion=False)
    assert "import sympy as _osp" in preamble
    assert "_cand_raw = RESULT_EXPR" in preamble
    assert ".xreplace(_sym_map)" in preamble
    assert "RESULT_EXPR = _cand_expr" in preamble
    assert "x = _oracle_syms['x']" in preamble
    assert "m = _oracle_syms['m']" in preamble


@pytest.mark.unit
def test_ast_helpers_target_assignment_and_strip_assertions() -> None:
    code = "import sympy as sp\nx = sp.Symbol('x')\nRESULT_EXPR = x**2\nassert RESULT_EXPR != 0\n"
    assert _has_target_assignment(code, "RESULT_EXPR") is True
    assert _has_target_assignment(code, "OTHER_VAR") is False
    assert _has_target_assignment("def f():\n    RESULT_EXPR = 1\n", "RESULT_EXPR") is False

    stripped = _strip_candidate_assertions(code)
    assert "assert " not in stripped
    assert "RESULT_EXPR = x ** 2" in stripped


@pytest.mark.unit
def test_evaluate_proposal_against_spec_empty_and_missing_contract_without_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbid_subprocess(*args: object, **kwargs: object) -> ProverCheckResult:
        raise AssertionError("run_sympy_check should not be called for invalid candidate contracts")

    monkeypatch.setattr("backend.orchestrator.constraint_spec.run_sympy_check", _forbid_subprocess)

    empty_spec = PhysicsConstraintSpec(title="Empty", checks=[])
    empty_outcome = evaluate_proposal_against_spec(empty_spec, "")
    assert empty_outcome.spec_pass_rate == 1.0
    assert empty_outcome.checks_total == 0
    assert empty_outcome.required_all_passed is True

    spec = PhysicsConstraintSpec(
        title="Contract Test",
        expected_symbols=["x"],
        checks=[
            ConstraintCheckSpec(
                name="c1",
                category="limit",
                sympy_code="assert RESULT_EXPR.subs(x, 0) == 0",
                required=True,
            ),
            ConstraintCheckSpec(
                name="c2",
                category="symmetry",
                sympy_code="assert RESULT_EXPR.subs(x, -x) == RESULT_EXPR",
                required=False,
            ),
        ],
    )

    # Empty candidate code
    out_empty = evaluate_proposal_against_spec(spec, "   ")
    assert out_empty.spec_pass_rate == 0.0
    assert out_empty.checks_passed == 0
    assert out_empty.checks_total == 2
    assert out_empty.required_all_passed is False
    assert all("empty" in r.detail.lower() for r in out_empty.results)

    # Missing target variable assignment
    out_missing = evaluate_proposal_against_spec(spec, "import sympy as sp\nx = sp.Symbol('x')\ny = x**2\n")
    assert out_missing.spec_pass_rate == 0.0
    assert out_missing.required_all_passed is False
    assert all("RESULT_EXPR" in r.detail for r in out_missing.results)

    # Syntax error
    out_syntax = evaluate_proposal_against_spec(spec, "RESULT_EXPR = (1 + ")
    assert out_syntax.spec_pass_rate == 0.0
    assert all("SyntaxError" in r.detail for r in out_syntax.results)

    # Unsafe AST
    out_unsafe = evaluate_proposal_against_spec(spec, "import os\nRESULT_EXPR = 1\n")
    assert out_unsafe.spec_pass_rate == 0.0
    assert all("AST sandbox" in r.detail for r in out_unsafe.results)


@pytest.mark.unit
def test_evaluate_proposal_against_spec_aggregates_mocked_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def _fake_run_sympy_check(
        code: str,
        timeout_seconds: float | None = None,
        *,
        require_assertion: bool = True,
    ) -> ProverCheckResult:
        del timeout_seconds
        calls.append(code)
        if not require_assertion:
            import re

            m = re.search(r"(__VPI_SPEC_RES_[0-9a-f]+__:)", code)
            marker = m.group(1) if m else ""
            return ProverCheckResult(
                prover="sympy",
                engine_used="sympy-ast-subprocess",
                code=code,
                status="VERIFIED",
                stdout=f"{marker}srepr:Pow(Symbol('x'), Integer(2))\n",
                stderr="",
                duration_ms=5.0,
            )
        passed = "REQUIRED_MARKER" in code
        return ProverCheckResult(
            prover="sympy",
            engine_used="sympy-ast-subprocess",
            code=code,
            status="VERIFIED" if passed else "FAILED",
            stdout="ok" if passed else "",
            stderr="" if passed else "AssertionError",
            duration_ms=12.5,
        )

    monkeypatch.setattr("backend.orchestrator.constraint_spec.run_sympy_check", _fake_run_sympy_check)

    spec = PhysicsConstraintSpec(
        title="Aggregation Test",
        expected_symbols=["x"],
        checks=[
            ConstraintCheckSpec(
                name="req_pass",
                category="limit",
                sympy_code="# REQUIRED_MARKER\nassert RESULT_EXPR.subs(x, 0) == 0",
                required=True,
            ),
            ConstraintCheckSpec(
                name="opt_fail",
                category="symmetry",
                sympy_code="assert RESULT_EXPR.subs(x, 1) == 99",
                required=False,
            ),
        ],
    )
    candidate = "import sympy as sp\nx = sp.Symbol('x')\nRESULT_EXPR = x**2\nassert False\n"
    outcome = evaluate_proposal_against_spec(spec, candidate)

    assert len(calls) == 3
    assert all("assert False" not in c for c in calls)
    assert outcome.checks_total == 2
    assert outcome.checks_passed == 1
    assert outcome.spec_pass_rate == 0.5
    assert outcome.required_all_passed is True
    assert outcome.results[0].passed is True
    assert outcome.results[1].passed is False
