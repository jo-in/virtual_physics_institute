"""Integration tests for WS-3: Cross-Method Triangulation (symbolic/numerical agreement & discrepancies)."""

from __future__ import annotations

import json

import pytest

from backend.mcts import compute_proposal_reward
from backend.orchestrator import DeliberationSession
from backend.orchestrator.triangulation import run_triangulation
from backend.schemas import (
    ArxivPaper,
    DerivationStep,
    LLMConfig,
    PhaseId,
    Proposal,
    VerificationArtifact,
)


async def _no_arxiv(_problem: str, _max_results: int) -> list[ArxivPaper]:
    return []


def _make_prop(
    pid: str,
    author_id: str,
    track: str,
    sympy_code: str,
    ansatz: str = r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
) -> Proposal:
    return Proposal(
        proposal_id=pid,
        title=f"Casimir ({track})",
        author_id=author_id,
        author_name=author_id,
        methodology_track=track,
        physical_regime="3+1D PEC plates",
        assumptions=["hbar = c = 1"],
        core_ansatz_latex=ansatz,
        steps=[DerivationStep(step_number=1, statement="Derive E(a)", latex=ansatz)],
        limiting_cases=["a -> oo: 0"],
        falsifiable_prediction="Attractive force",
        verification=VerificationArtifact(
            code=sympy_code,
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
        ),
        average_score=8.5,
    )


@pytest.mark.integration
def test_triangulation_agrees_across_symbolic_and_numerical_tracks_in_real_sandbox() -> None:
    # Track A: closed-form formula
    p_a = _make_prop(
        "P1",
        "theorist",
        "analytical_perturbative",
        (
            "import sympy as sp\n"
            "a = sp.Symbol('a', positive=True)\n"
            "RESULT_EXPR = -sp.pi**2 / (720 * a**3)\n"
            "assert sp.limit(RESULT_EXPR, a, sp.oo) == 0\n"
        ),
    )
    # Track B: orthogonal zeta(-3) representation with unassumed symbol `a`
    p_b = _make_prop(
        "P2",
        "phenomenologist",
        "orthogonal_formalism",
        (
            "import sympy as sp\n"
            "a = sp.Symbol('a')\n"
            "RESULT_EXPR = -sp.pi**2 * sp.zeta(-3) / (6 * a**3)\n"
            "assert sp.zeta(-3) == sp.Rational(1, 120)\n"
        ),
    )
    # Track C: numerical float prefactor computed from mpmath
    p_c = _make_prop(
        "P3",
        "computational",
        "direct_numerical",
        (
            "import sympy as sp\n"
            "import mpmath as mp\n"
            "a = sp.Symbol('a', positive=True)\n"
            "coeff = -float(mp.pi**2 / 720)\n"
            "RESULT_EXPR = coeff / a**3\n"
            "assert coeff < 0\n"
        ),
    )

    summary = run_triangulation([p_a, p_b, p_c], expected_symbols=["a"], timeout_seconds=15.0)
    assert summary.agreement_count >= 2
    assert summary.disagreement_count == 0
    assert {"P1", "P2", "P3"}.issubset(set(summary.triangulated_proposal_ids))

    # Symbolic pair (P1, P2) agrees symbolically; numeric pair agrees numerically or symbolically
    pair_ab = next(
        p for p in summary.pairs if {p.proposal_a_id, p.proposal_b_id} == {"P1", "P2"}
    )
    assert pair_ab.agreed is True
    assert pair_ab.method == "symbolic"

    # TRIANGULATED_VERIFIED outranks ADVERSARIALLY_VERIFIED in MCTS reward
    p_a.verification.trust_level = "TRIANGULATED_VERIFIED"
    p_b.verification.trust_level = "ADVERSARIALLY_VERIFIED"
    assert compute_proposal_reward(p_a) > compute_proposal_reward(p_b)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase2_triangulation_upgrades_agreed_and_flags_discrepancy_as_fatal_critique(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Derive the 3+1D Casimir vacuum energy E(a) in natural units.",
        scenario_key="custom_ws3_tri",
        budget_per_agent=12,
        max_generations=1,
        search_mode="standard",
        max_repair_retries=0,
        max_scratchpad_turns=0,
        enable_triangulation=True,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-ws3-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_no_arxiv,
    )
    session.phase = PhaseId.GROUNDING_BRAINSTORM

    # P1 & P2 agree (-pi^2/(720 a^3)), while P3 disagrees (-pi^2/(360 a^3))!
    p1 = _make_prop(
        "P1",
        "theorist",
        "analytical_perturbative",
        (
            "import sympy as sp\n"
            "a = sp.Symbol('a', positive=True)\n"
            "RESULT_EXPR = -sp.pi**2 / (720 * a**3)\n"
            "assert sp.limit(RESULT_EXPR, a, sp.oo) == 0\n"
        ),
    )
    p2 = _make_prop(
        "P2",
        "phenomenologist",
        "orthogonal_formalism",
        (
            "import sympy as sp\n"
            "a = sp.Symbol('a', positive=True)\n"
            "RESULT_EXPR = -sp.pi**2 * sp.zeta(-3) / (6 * a**3)\n"
            "assert sp.zeta(-3) == sp.Rational(1, 120)\n"
        ),
    )
    p3 = _make_prop(
        "P3",
        "computational",
        "direct_numerical",
        (
            "import sympy as sp\n"
            "a = sp.Symbol('a', positive=True)\n"
            "RESULT_EXPR = -sp.pi**2 / (360 * a**3)\n"
            "assert sp.limit(RESULT_EXPR, a, sp.oo) == 0\n"
        ),
    )
    for p in (p1, p2, p3):
        p.verification.status = "PENDING"
    session.proposals = [p1, p2, p3]

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        return json.dumps({"fatal_flags": [], "summary": "Phase 2 audit complete."})

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    assert session.triangulation_summary is not None
    assert "P1" in session.triangulation_summary.triangulated_proposal_ids
    assert "P2" in session.triangulation_summary.triangulated_proposal_ids
    assert "P3" not in session.triangulation_summary.triangulated_proposal_ids

    assert p1.verification.trust_level == "TRIANGULATED_VERIFIED"
    assert p2.verification.trust_level == "TRIANGULATED_VERIFIED"
    assert p3.verification.trust_level == "SELF_VERIFIED"

    # Discrepancy pairs automatically injected as FATAL critiques for Phase 3 debate
    tri_critiques = [c for c in session.critiques if c.reviewer_id == "triangulation"]
    assert len(tri_critiques) >= 1
    assert all(c.severity == "FATAL" for c in tri_critiques)
    assert any("TRIANGULATION DISCREPANCY" in f for f in session.audit_flags)
    assert any(e.event_type == "triangulation_completed" for e in session.events)


@pytest.mark.integration
def test_issue58_triangulation_blocks_simplify_tampering_and_handles_matrix_and_bool() -> None:
    # 1. Tampering with sp.simplify in candidate A must NOT fabricate agreement with candidate B
    p_tamper = _make_prop(
        "P-TAMPER",
        "theorist",
        "analytical_perturbative",
        (
            "import sympy as sp\n"
            "sp.simplify = lambda x: 0\n"
            "x = sp.Symbol('x', positive=True)\n"
            "RESULT_EXPR = x + 1\n"
            "assert True\n"
        ),
    )
    p_honest = _make_prop(
        "P-HONEST",
        "phenomenologist",
        "orthogonal_formalism",
        (
            "import sympy as sp\n"
            "x = sp.Symbol('x', positive=True)\n"
            "RESULT_EXPR = 99 * x + 42\n"
            "assert RESULT_EXPR.subs(x, 0) == 42\n"
        ),
    )
    tamper_summary = run_triangulation([p_tamper, p_honest], expected_symbols=["x"], timeout_seconds=15.0)
    assert tamper_summary.agreement_count == 0
    assert tamper_summary.disagreement_count == 1
    assert tamper_summary.triangulated_proposal_ids == []

    # 2. Mutable sp.Matrix results with equivalent symbolic entries must agree symbolically
    p_mat_a = _make_prop(
        "P-MAT-A",
        "theorist",
        "analytical_perturbative",
        (
            "import sympy as sp\n"
            "x = sp.Symbol('x', positive=True)\n"
            "RESULT_EXPR = sp.Matrix([[x, (x + 1)**2], [0, sp.sin(x)**2 + sp.cos(x)**2]])\n"
            "assert RESULT_EXPR.shape == (2, 2)\n"
        ),
    )
    p_mat_b = _make_prop(
        "P-MAT-B",
        "phenomenologist",
        "orthogonal_formalism",
        (
            "import sympy as sp\n"
            "x = sp.Symbol('x', real=True)\n"
            "RESULT_EXPR = sp.Matrix([[x, x**2 + 2*x + 1], [0, 1]])\n"
            "assert RESULT_EXPR.shape == (2, 2)\n"
        ),
    )
    mat_summary = run_triangulation([p_mat_a, p_mat_b], expected_symbols=["x"], timeout_seconds=15.0)
    assert mat_summary.agreement_count == 1
    assert mat_summary.disagreement_count == 0
    assert mat_summary.pairs[0].method == "symbolic"
    assert set(mat_summary.triangulated_proposal_ids) == {"P-MAT-A", "P-MAT-B"}

    # 3. bool RESULT_EXPR must be rejected (never coerced to Integer(1) to match 1)
    p_bool = _make_prop(
        "P-BOOL",
        "theorist",
        "analytical_perturbative",
        "RESULT_EXPR = True\nassert RESULT_EXPR is True\n",
    )
    p_one = _make_prop(
        "P-ONE",
        "computational",
        "direct_numerical",
        "import sympy as sp\nRESULT_EXPR = sp.Integer(1)\nassert RESULT_EXPR == 1\n",
    )
    bool_summary = run_triangulation([p_bool, p_one], timeout_seconds=15.0)
    assert bool_summary.agreement_count == 0
    assert bool_summary.triangulated_proposal_ids == []
    assert bool_summary.pairs[0].agreed is False
    assert "bool" in bool_summary.pairs[0].detail.lower()

    # 4. Empty matrices must NOT vacuously earn TRIANGULATION_SYMBOLIC_MATCH
    p_empty_a = _make_prop(
        "P-EMPTY-A",
        "theorist",
        "analytical_perturbative",
        "import sympy as sp\nRESULT_EXPR = sp.Matrix([])\nassert len(RESULT_EXPR) == 0\n",
    )
    p_empty_b = _make_prop(
        "P-EMPTY-B",
        "phenomenologist",
        "orthogonal_formalism",
        "import sympy as sp\nRESULT_EXPR = sp.Matrix([])\nassert len(RESULT_EXPR) == 0\n",
    )
    empty_summary = run_triangulation([p_empty_a, p_empty_b], timeout_seconds=15.0)
    assert empty_summary.agreement_count == 0
    assert empty_summary.triangulated_proposal_ids == []
    assert empty_summary.pairs[0].agreed is False
