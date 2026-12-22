"""Unit tests for WS-3 Cross-Method Triangulation (zero subprocess/DB/HTTP)."""

from __future__ import annotations

import pytest

from backend.orchestrator import triangulation
from backend.orchestrator.triangulation import (
    _build_pair_agreement_script,
    _has_result_expr,
    _strip_assertions,
    assign_methodology_tracks,
    check_pair_agreement,
    methodology_track_instruction,
    run_triangulation,
)
from backend.provers.sandbox import UnsafeVerificationCodeError, validate_verification_ast
from backend.schemas import (
    DerivationStep,
    Proposal,
    ProverCheckResult,
    TriangulationPairResult,
    VerificationArtifact,
    VerificationStatus,
)


def _make_proposal(
    proposal_id: str,
    *,
    author_id: str = "theorist",
    track: str = "analytical_perturbative",
    code: str = "import sympy as sp\nx = sp.Symbol('x')\nRESULT_EXPR = x**2\nassert RESULT_EXPR.subs(x, 2) == 4\n",
    status: VerificationStatus = "VERIFIED",
    pruned: bool = False,
) -> Proposal:
    return Proposal(
        proposal_id=proposal_id,
        title=f"Proposal {proposal_id}",
        author_id=author_id,
        author_name=f"Dr. {author_id}",
        methodology_track=track,
        physical_regime="weak coupling",
        assumptions=["unitarity"],
        core_ansatz_latex=r"x^2",
        steps=[DerivationStep(step_number=1, statement="Compute", latex=r"x^2")],
        limiting_cases=["x -> 0"],
        falsifiable_prediction="f(2) = 4",
        verification=VerificationArtifact(code=code, status=status),
        pruned=pruned,
    )


@pytest.mark.unit
def test_assign_methodology_tracks_maps_all_roles() -> None:
    roles = {
        "theorist": "formal_theorist",
        "comp": "computational",
        "pheno": "phenomenologist",
        "scholar_1": "scholar",
        "scholar_2": "repair_scholar",
        "custom_proposer": "proposer",
        "unknown_agent": "referee",
    }
    tracks = assign_methodology_tracks(roles)
    assert tracks == {
        "theorist": "analytical_perturbative",
        "comp": "direct_numerical",
        "pheno": "orthogonal_formalism",
        "scholar_1": "wildcard_synthesis",
        "scholar_2": "wildcard_synthesis",
        "custom_proposer": "wildcard_synthesis",
        "unknown_agent": "wildcard_synthesis",
    }


@pytest.mark.unit
def test_methodology_track_instruction_covers_all_tracks_and_result_expr() -> None:
    expected_keywords = {
        "analytical_perturbative": ("Track A", "RESULT_EXPR"),
        "orthogonal_formalism": ("Track B", "RESULT_EXPR"),
        "direct_numerical": ("Track C", "scipy", "mpmath", "RESULT_EXPR"),
        "wildcard_synthesis": ("Track D", "RESULT_EXPR"),
    }
    for track, tokens in expected_keywords.items():
        text = methodology_track_instruction(track)
        for token in tokens:
            assert token in text

    # Unknown track falls back cleanly to wildcard synthesis
    fallback = methodology_track_instruction("nonexistent_track")
    assert "Track D" in fallback
    assert "RESULT_EXPR" in fallback


@pytest.mark.unit
def test_has_result_expr_and_strip_assertions() -> None:
    code = (
        "import sympy as sp\n"
        "x = sp.Symbol('x')\n"
        "RESULT_EXPR = sp.sin(x)**2 + sp.cos(x)**2\n"
        "assert sp.simplify(RESULT_EXPR - 1) == 0\n"
    )
    assert _has_result_expr(code) is True
    assert _has_result_expr("x = 1\nassert x == 1\n") is False
    assert _has_result_expr("def f():\n    RESULT_EXPR = 1\n") is False
    assert _has_result_expr("def broken(:\n") is False

    stripped = _strip_assertions(code)
    assert "assert " not in stripped
    assert "RESULT_EXPR" in stripped


@pytest.mark.unit
def test_build_pair_agreement_script_passes_ast_validation() -> None:
    code_a = (
        "import sympy as sp\n"
        "g = sp.Symbol('g', positive=True)\n"
        "RESULT_EXPR = (g + 1)**2\n"
        "assert RESULT_EXPR.subs(g, 1) == 4\n"
    )
    code_b = (
        "import sympy as sp\n"
        "g = sp.Symbol('g', real=True)\n"
        "RESULT_EXPR = g**2 + 2*g + 1\n"
        "assert RESULT_EXPR.subs(g, 0) == 1\n"
    )
    script = _build_pair_agreement_script(
        code_a,
        code_b,
        expected_symbols=["g"],
        symbol_assumptions={"g": "positive=True", "bad": "__import__('os')"},
        rel_tol=1e-4,
    )
    # Must pass AST validation WITH require_assertion=True
    validate_verification_ast(script, require_assertion=True)
    assert "def _run_a():" in script
    assert "def _run_b():" in script
    assert "TRIANGULATION_SYMBOLIC_MATCH" in script
    assert "TRIANGULATION_NUMERIC_MATCH" in script
    assert "TRIANGULATION_MAX_REL_ERR" in script
    assert "eval(" not in script
    assert "exec(" not in script
    assert "sympify" not in script
    assert ".format(" not in script


@pytest.mark.unit
def test_build_pair_agreement_script_rejects_unsafe_input() -> None:
    safe_code = "import sympy as sp\nRESULT_EXPR = sp.Integer(1)\n"
    unsafe_code = "import os\nRESULT_EXPR = 1\n"
    with pytest.raises(UnsafeVerificationCodeError):
        _build_pair_agreement_script(safe_code, unsafe_code)


@pytest.mark.unit
def test_check_pair_agreement_skips_when_result_expr_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    called = False

    def _fail_if_called(*args: object, **kwargs: object) -> ProverCheckResult:
        nonlocal called
        called = True
        return ProverCheckResult(prover="sympy", engine_used="mock", code="", status="VERIFIED")

    monkeypatch.setattr(triangulation, "run_sympy_check", _fail_if_called)

    prop_with = _make_proposal("p1", track="analytical_perturbative")
    prop_without = _make_proposal(
        "p2",
        author_id="computational",
        track="direct_numerical",
        code="import sympy as sp\nx = sp.Symbol('x')\nassert x + 1 == 1 + x\n",
    )

    res_a = check_pair_agreement(prop_without, prop_with)
    assert res_a.method == "skipped"
    assert res_a.agreed is False
    assert "p2" in res_a.detail
    assert called is False

    res_b = check_pair_agreement(prop_with, prop_without)
    assert res_b.method == "skipped"
    assert res_b.agreed is False
    assert "p2" in res_b.detail
    assert called is False


@pytest.mark.unit
def test_check_pair_agreement_parses_symbolic_numeric_and_discrepancy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prop_a = _make_proposal("p1", author_id="theorist", track="analytical_perturbative")
    prop_b = _make_proposal("p2", author_id="computational", track="direct_numerical")

    monkeypatch.setattr(
        triangulation,
        "run_sympy_check",
        lambda script, timeout_seconds=None, require_assertion=True: ProverCheckResult(
            prover="sympy",
            engine_used="mock",
            code=script,
            status="VERIFIED",
            stdout="TRIANGULATION_SYMBOLIC_MATCH\nTRIANGULATION_MAX_REL_ERR=0.00000000e+00\n",
            duration_ms=12.5,
        ),
    )
    sym_res = check_pair_agreement(prop_a, prop_b)
    assert sym_res.method == "symbolic"
    assert sym_res.agreed is True
    assert sym_res.max_rel_error == 0.0
    assert sym_res.duration_ms == 12.5

    monkeypatch.setattr(
        triangulation,
        "run_sympy_check",
        lambda script, timeout_seconds=None, require_assertion=True: ProverCheckResult(
            prover="sympy",
            engine_used="mock",
            code=script,
            status="VERIFIED",
            stdout="TRIANGULATION_MAX_REL_ERR=2.50000000e-06\nTRIANGULATION_NUMERIC_MATCH\n",
            duration_ms=18.0,
        ),
    )
    num_res = check_pair_agreement(prop_a, prop_b)
    assert num_res.method == "numeric"
    assert num_res.agreed is True
    assert num_res.max_rel_error == pytest.approx(2.5e-6)

    monkeypatch.setattr(
        triangulation,
        "run_sympy_check",
        lambda script, timeout_seconds=None, require_assertion=True: ProverCheckResult(
            prover="sympy",
            engine_used="mock",
            code=script,
            status="FAILED",
            stdout="TRIANGULATION_MAX_REL_ERR=4.20000000e-01\n",
            stderr="AssertionError: Cross-method discrepancy: max_rel_error=0.42",
            duration_ms=15.0,
        ),
    )
    fail_res = check_pair_agreement(prop_a, prop_b)
    assert fail_res.method == "numeric"
    assert fail_res.agreed is False
    assert fail_res.max_rel_error == pytest.approx(0.42)
    assert "discrepancy" in fail_res.detail.lower()


@pytest.mark.unit
def test_run_triangulation_aggregates_cross_track_pairs(monkeypatch: pytest.MonkeyPatch) -> None:
    p1 = _make_proposal("p1", author_id="theorist", track="analytical_perturbative")
    p2 = _make_proposal("p2", author_id="computational", track="direct_numerical")
    p3 = _make_proposal("p3", author_id="phenomenologist", track="orthogonal_formalism")
    p4_same_track = _make_proposal("p4", author_id="theorist_2", track="analytical_perturbative")
    p5_failed = _make_proposal("p5", author_id="scholar_1", track="wildcard_synthesis", status="FAILED")
    p6_pruned = _make_proposal("p6", author_id="scholar_2", track="wildcard_synthesis", pruned=True)

    checked_pairs: list[tuple[str, str]] = []

    def _fake_check(
        prop_a: Proposal,
        prop_b: Proposal,
        **kwargs: object,
    ) -> TriangulationPairResult:
        pair_key = (prop_a.proposal_id, prop_b.proposal_id)
        checked_pairs.append(pair_key)
        if pair_key == ("p1", "p2"):
            return TriangulationPairResult(
                proposal_a_id="p1",
                proposal_b_id="p2",
                track_a=prop_a.methodology_track,
                track_b=prop_b.methodology_track,
                method="symbolic",
                agreed=True,
                max_rel_error=0.0,
            )
        if pair_key == ("p1", "p3"):
            return TriangulationPairResult(
                proposal_a_id="p1",
                proposal_b_id="p3",
                track_a=prop_a.methodology_track,
                track_b=prop_b.methodology_track,
                method="numeric",
                agreed=False,
                max_rel_error=0.25,
                detail="Discrepancy between p1 and p3",
            )
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="skipped",
            agreed=False,
            detail="Skipped",
        )

    monkeypatch.setattr(triangulation, "check_pair_agreement", _fake_check)

    summary = run_triangulation([p1, p2, p3, p4_same_track, p5_failed, p6_pruned], max_pairs=6)

    # p1 & p4 share analytical_perturbative so ("p1", "p4") must NOT be checked;
    # p5 (FAILED) and p6 (pruned) must be excluded.
    assert ("p1", "p4") not in checked_pairs
    assert all("p5" not in pair and "p6" not in pair for pair in checked_pairs)
    assert ("p1", "p2") in checked_pairs
    assert ("p1", "p3") in checked_pairs

    assert summary.triangulated_proposal_ids == ["p1", "p2"]
    assert summary.agreement_count == 1
    assert summary.disagreement_count == 1
    assert len(summary.discrepancy_pairs) == 1
    assert summary.discrepancy_pairs[0].proposal_a_id == "p1"
    assert summary.discrepancy_pairs[0].proposal_b_id == "p3"
    assert len(summary.pairs) == len(checked_pairs)


@pytest.mark.unit
def test_run_triangulation_empty_tracks_falls_back_to_distinct_authors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    p1 = _make_proposal("p1", author_id="theorist", track="")
    p2 = _make_proposal("p2", author_id="theorist", track="")
    p3 = _make_proposal("p3", author_id="computational", track="")

    seen: list[tuple[str, str]] = []

    def _fake_check(prop_a: Proposal, prop_b: Proposal, **kwargs: object) -> TriangulationPairResult:
        seen.append((prop_a.proposal_id, prop_b.proposal_id))
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            method="symbolic",
            agreed=True,
            max_rel_error=0.0,
        )

    monkeypatch.setattr(triangulation, "check_pair_agreement", _fake_check)

    summary = run_triangulation([p1, p2, p3], max_pairs=1)
    # Same-author (p1, p2) is skipped; (p1, p3) is selected and max_pairs=1 stops there.
    assert seen == [("p1", "p3")]
    assert summary.triangulated_proposal_ids == ["p1", "p3"]
    assert summary.agreement_count == 1
    assert summary.disagreement_count == 0
