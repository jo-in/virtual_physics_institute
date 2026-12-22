"""Unit tests for Verified Lemma Graph & Convention Registry (WS-4)."""

from __future__ import annotations

import ast
from unittest.mock import patch

import pytest

from backend.lemma_graph import (
    ConventionRegistry,
    LemmaGraph,
    LemmaNode,
    build_lemma_plan_prompt,
    build_lemma_prove_prompt,
    parse_lemma_plan_payload,
    verify_lemma_node,
    verify_lemma_node_async,
)
from backend.provers.sandbox import UnsafeVerificationCodeError, validate_verification_ast
from backend.schemas import ArxivPaper, ProverCheckResult


def _make_sample_graph() -> LemmaGraph:
    conv = ConventionRegistry(
        metric_signature="(-,+,+,+)",
        units="natural (hbar = c = 1)",
        conventions={"fourier": "e^{-i k x}"},
        symbol_definitions={"m": "particle mass", "x": "spatial coordinate"},
    )
    graph = LemmaGraph(session_id="sess-1", conventions=conv)
    graph.add_lemma(
        LemmaNode(
            lemma_id="L1",
            title="Base Identity",
            statement="Define base quadratic expression.",
            depends_on=[],
            exported_expr_name="BASE_EXPR",
            latex=r"f(x) = x^2 - 1",
            sympy_code="import sympy as sp\nx = sp.Symbol('x')\nBASE_EXPR = x**2 - 1\nassert sp.factor(BASE_EXPR) == (x - 1)*(x + 1)",
            verification_status="VERIFIED",
            trust_level="SELF_VERIFIED",
        )
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L2",
            title="Independent Branch",
            statement="Define independent linear factor.",
            depends_on=[],
            exported_expr_name="UNRELATED_EXPR",
            latex=r"g(y) = 3y + 2",
            sympy_code="import sympy as sp\ny = sp.Symbol('y')\nUNRELATED_EXPR = 3*y + 2\nassert UNRELATED_EXPR.subs(y, 0) == 2",
            verification_status="VERIFIED",
            trust_level="SELF_VERIFIED",
        )
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L3",
            title="Derived Derivative",
            statement="Differentiate BASE_EXPR with respect to x.",
            depends_on=["L1"],
            exported_expr_name="DERIV_EXPR",
            latex=r"f'(x) = 2x",
            sympy_code="DERIV_EXPR = sp.diff(BASE_EXPR, x)\nassert sp.simplify(DERIV_EXPR - 2*x) == 0",
            verification_status="PENDING",
        )
    )
    graph.add_lemma(
        LemmaNode(
            lemma_id="L4",
            title="Final Combination",
            statement="Combine DERIV_EXPR and UNRELATED_EXPR.",
            depends_on=["L3", "L2"],
            exported_expr_name="RESULT_EXPR",
            latex=r"R = 2x + 3y + 2",
            sympy_code="RESULT_EXPR = DERIV_EXPR + UNRELATED_EXPR\nassert sp.simplify(RESULT_EXPR - (2*x + 3*y + 2)) == 0",
            verification_status="PENDING",
        )
    )
    return graph


@pytest.mark.unit
def test_topological_order_preserves_insertion_order() -> None:
    graph = _make_sample_graph()
    assert graph.topological_order() == ["L1", "L2", "L3", "L4"]
    assert graph.transitive_dependencies("L4") == ["L1", "L2", "L3"]
    assert graph.transitive_dependencies("L3") == ["L1"]
    assert graph.transitive_dependencies("L1") == []


@pytest.mark.unit
def test_unknown_dependency_rejection() -> None:
    graph = LemmaGraph(session_id="sess-err")
    with pytest.raises(ValueError, match="Unknown dependency"):
        graph.add_lemma(
            LemmaNode(
                lemma_id="L1",
                title="Bad Dep",
                statement="Depends on missing lemma.",
                depends_on=["L_MISSING"],
            )
        )
    assert "L1" not in graph.nodes


@pytest.mark.unit
def test_cycle_rejection_and_rollback() -> None:
    graph = LemmaGraph(session_id="sess-cycle")
    l1 = LemmaNode(lemma_id="L1", title="First", statement="S1")
    l2 = LemmaNode(lemma_id="L2", title="Second", statement="S2", depends_on=["L1"])
    graph.add_lemma(l1)
    graph.add_lemma(l2)

    # Attempt to overwrite L1 so it depends on L2 -> creates cycle L1 <-> L2
    with pytest.raises(ValueError, match="Cycle detected"):
        graph.add_lemma(
            LemmaNode(lemma_id="L1", title="First Cyclic", statement="S1", depends_on=["L2"])
        )
    # Previous L1 must be preserved intact after rollback
    assert graph.nodes["L1"].depends_on == []
    assert graph.nodes["L1"].title == "First"

    # Attempt to add a self-cyclic new node -> must roll back insertion
    with pytest.raises(ValueError, match="Cycle detected"):
        graph.add_lemma(
            LemmaNode(lemma_id="L3", title="Self Cycle", statement="S3", depends_on=["L3"])
        )
    assert "L3" not in graph.nodes


@pytest.mark.unit
def test_ready_and_failing_lemmas() -> None:
    graph = _make_sample_graph()
    # L1 and L2 are VERIFIED; L3 depends on L1 (ready); L4 depends on L3 (not ready)
    assert [n.lemma_id for n in graph.ready_lemmas()] == ["L3"]
    assert graph.failing_lemmas() == []

    # Mark L3 as FAILED -> should appear in failing_lemmas (deps L1 are VERIFIED)
    graph.nodes["L3"].verification_status = "FAILED"
    assert graph.ready_lemmas() == []
    assert [n.lemma_id for n in graph.failing_lemmas()] == ["L3"]

    # If L4 is also FAILED, it should NOT appear in failing_lemmas because L3 is not VERIFIED
    graph.nodes["L4"].verification_status = "FAILED"
    assert [n.lemma_id for n in graph.failing_lemmas()] == ["L3"]

    # Mark L3 VERIFIED -> now L4 is in failing_lemmas
    graph.nodes["L3"].verification_status = "VERIFIED"
    assert [n.lemma_id for n in graph.failing_lemmas()] == ["L4"]


@pytest.mark.unit
def test_build_dependency_context_is_bounded() -> None:
    graph = _make_sample_graph()
    ctx = graph.build_dependency_context("L3")

    # Conventions and direct dependency L1 must be included
    assert "(-,+,+,+)" in ctx
    assert "natural (hbar = c = 1)" in ctx
    assert "fourier: e^{-i k x}" in ctx
    assert "L1" in ctx
    assert "Base Identity" in ctx
    assert "BASE_EXPR" in ctx
    assert r"f(x) = x^2 - 1" in ctx

    # Unrelated lemma L2 and downstream lemma L4 must be excluded
    assert "L2" not in ctx
    assert "UNRELATED_EXPR" not in ctx
    assert "Independent Branch" not in ctx
    assert "L4" not in ctx
    assert "RESULT_EXPR" not in ctx

    # For L4, direct deps are L3 and L2; transitive-only dep L1 must NOT appear
    ctx_l4 = graph.build_dependency_context("L4")
    assert "[L3]" in ctx_l4
    assert "[L2]" in ctx_l4
    assert "[L1]" not in ctx_l4
    assert "Base Identity" not in ctx_l4
    assert r"f(x) = x^2 - 1" not in ctx_l4


@pytest.mark.unit
def test_assemble_sandbox_script_strips_upstream_asserts_and_passes_ast() -> None:
    graph = _make_sample_graph()
    graph.nodes["L3"].verification_status = "VERIFIED"

    script = graph.assemble_sandbox_script("L4")

    # Must pass AST validation with require_assertion=True
    validate_verification_ast(script, require_assertion=True)

    # Parse AST and verify only target L4's assertion remains (1 Assert total)
    tree = ast.parse(script)
    asserts = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    assert len(asserts) == 1
    assert "RESULT_EXPR" in ast.unparse(asserts[0])

    # Upstream symbols must still be defined
    assert "BASE_EXPR" in script
    assert "UNRELATED_EXPR" in script
    assert "DERIV_EXPR" in script


@pytest.mark.unit
def test_compose_final_proposal_code_keeps_terminal_assertions() -> None:
    graph = _make_sample_graph()
    graph.nodes["L3"].verification_status = "VERIFIED"
    graph.nodes["L4"].verification_status = "VERIFIED"

    composed = graph.compose_final_proposal_code()
    validate_verification_ast(composed, require_assertion=True)

    tree = ast.parse(composed)
    asserts = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
    # Only terminal node L4 keeps its assertion; L1, L2, L3 are non-terminal
    assert len(asserts) == 1
    assert "RESULT_EXPR" in ast.unparse(asserts[0])
    assert "BASE_EXPR" in composed
    assert "UNRELATED_EXPR" in composed
    assert "DERIV_EXPR" in composed


@pytest.mark.unit
def test_parse_lemma_plan_payload_valid_and_invalid() -> None:
    valid_payload = {
        "conventions": {
            "metric_signature": "(+,-,-,-)",
            "units": "natural (hbar = c = 1)",
            "conventions": {"index": "Greek 0..3"},
            "symbol_definitions": {"c": "speed of light"},
        },
        "lemmas": [
            {
                "lemma_id": "L1",
                "title": "Setup",
                "statement": "Define Lagrangian.",
                "depends_on": [],
                "exported_expr_name": "LAGRANGIAN",
            },
            {
                "lemma_id": "L2",
                "title": "Euler-Lagrange",
                "statement": "Derive equations of motion.",
                "depends_on": ["L1"],
                "exported_expr_name": "RESULT_EXPR",
            },
        ],
    }
    graph = parse_lemma_plan_payload(valid_payload, session_id="sess-ok")
    assert graph is not None
    assert graph.session_id == "sess-ok"
    assert graph.conventions.metric_signature == "(+,-,-,-)"
    assert graph.topological_order() == ["L1", "L2"]
    assert graph.nodes["L2"].exported_expr_name == "RESULT_EXPR"

    # Cyclic payload must return None
    cyclic_payload = {
        "conventions": {},
        "lemmas": [
            {
                "lemma_id": "L1",
                "title": "A",
                "statement": "SA",
                "depends_on": ["L2"],
                "exported_expr_name": "A_EXPR",
            },
            {
                "lemma_id": "L2",
                "title": "B",
                "statement": "SB",
                "depends_on": ["L1"],
                "exported_expr_name": "RESULT_EXPR",
            },
        ],
    }
    assert parse_lemma_plan_payload(cyclic_payload) is None

    # Too few lemmas (< 2) must return None
    too_few = {
        "lemmas": [
            {
                "lemma_id": "L1",
                "title": "Only One",
                "statement": "S",
                "depends_on": [],
                "exported_expr_name": "RESULT_EXPR",
            }
        ]
    }
    assert parse_lemma_plan_payload(too_few) is None

    # Invalid exported_expr_name identifier must return None
    bad_ident = {
        "lemmas": [
            {
                "lemma_id": "L1",
                "title": "A",
                "statement": "SA",
                "depends_on": [],
                "exported_expr_name": "not-valid-ident",
            },
            {
                "lemma_id": "L2",
                "title": "B",
                "statement": "SB",
                "depends_on": ["L1"],
                "exported_expr_name": "RESULT_EXPR",
            },
        ]
    }
    assert parse_lemma_plan_payload(bad_ident) is None

    # Unknown dependency must return None
    unknown_dep = {
        "lemmas": [
            {
                "lemma_id": "L1",
                "title": "A",
                "statement": "SA",
                "depends_on": ["L_NOPE"],
                "exported_expr_name": "A_EXPR",
            },
            {
                "lemma_id": "L2",
                "title": "B",
                "statement": "SB",
                "depends_on": ["L1"],
                "exported_expr_name": "RESULT_EXPR",
            },
        ]
    }
    assert parse_lemma_plan_payload(unknown_dep) is None


@pytest.mark.unit
def test_prompt_builders() -> None:
    paper = ArxivPaper(
        arxiv_id="2401.00001",
        title="Test Paper",
        authors=["A. Author"],
        published="2024-01-01",
        primary_category="hep-th",
        summary="Abstract text",
        key_constraint="Unitarity bound c > 0",
        url="https://arxiv.org/abs/2401.00001",
    )
    plan_prompt = build_lemma_plan_prompt(
        "Compute beta function",
        ["Keep conventions explicit"],
        [paper],
        constraint_spec_contract="CONTRACT: RESULT_EXPR must be real",
    )
    assert "RESULT_EXPR" in plan_prompt
    assert "2401.00001: Unitarity bound c > 0" in plan_prompt
    assert "CONTRACT: RESULT_EXPR must be real" in plan_prompt

    graph = _make_sample_graph()
    prove_prompt = build_lemma_prove_prompt(
        "Compute derivative",
        graph.nodes["L3"],
        graph.build_dependency_context("L3"),
        max_scratchpad_turns=2,
    )
    assert "DERIV_EXPR" in prove_prompt
    assert "Optional Compute Lab Scratchpad" in prove_prompt
    assert "do not use .format()" in prove_prompt


@pytest.mark.unit
def test_verify_lemma_node_mocked_pass_fail_and_unsafe() -> None:
    graph = _make_sample_graph()

    mock_pass = ProverCheckResult(
        prover="sympy",
        engine_used="sympy-ast-subprocess",
        code="",
        status="VERIFIED",
        stdout="ok",
        stderr="",
        duration_ms=12.0,
    )
    with patch("backend.lemma_graph.run_sympy_check", return_value=mock_pass) as mocked:
        res = verify_lemma_node(graph, "L3", timeout_seconds=5.0)
        assert res.status == "VERIFIED"
        assert mocked.call_count == 1
        _, kwargs = mocked.call_args
        assert kwargs["timeout_seconds"] == 5.0
        assert kwargs["require_assertion"] is True

    node = graph.nodes["L3"]
    assert node.verification_status == "VERIFIED"
    assert node.trust_level == "SELF_VERIFIED"
    assert node.stdout == "ok"
    assert node.attempt_count == 1

    # Unsafe code must be caught before calling run_sympy_check
    graph.nodes["L4"].sympy_code = "import os\nassert os.getcwd()"
    with patch("backend.lemma_graph.run_sympy_check") as mocked_never:
        res_bad = verify_lemma_node(graph, "L4")
        assert res_bad.status == "FAILED"
        assert "Assembly/AST Error" in res_bad.stderr
        assert mocked_never.call_count == 0
    assert graph.nodes["L4"].verification_status == "FAILED"
    assert graph.nodes["L4"].trust_level == "UNVERIFIED"
    assert graph.nodes["L4"].attempt_count == 1

    with pytest.raises(UnsafeVerificationCodeError):
        graph.assemble_sandbox_script("L4")


@pytest.mark.unit
async def test_verify_lemma_node_async_mocked() -> None:
    graph = _make_sample_graph()
    mock_fail = ProverCheckResult(
        prover="sympy",
        engine_used="sympy-ast-subprocess",
        code="",
        status="FAILED",
        stdout="",
        stderr="AssertionError",
        duration_ms=5.0,
    )
    with patch("backend.lemma_graph.run_sympy_check", return_value=mock_fail):
        res = await verify_lemma_node_async(graph, "L3")
        assert res.status == "FAILED"
    assert graph.nodes["L3"].verification_status == "FAILED"
    assert graph.nodes["L3"].trust_level == "UNVERIFIED"
    assert graph.nodes["L3"].stderr == "AssertionError"
    assert graph.nodes["L3"].attempt_count == 1
