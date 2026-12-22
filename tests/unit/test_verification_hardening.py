"""Unit tests for verification strength, formula coupling, trust provenance, and MCTS rewards."""

from __future__ import annotations

import pytest

from backend.mcts import compute_proposal_reward
from backend.provers.coupling import analyze_verification_strength, apply_verification_strength
from backend.schemas import (
    DerivationStep,
    DualFormatReport,
    Proposal,
    ProverCheckResult,
    VerificationArtifact,
)


@pytest.mark.unit
def test_strength_analyzer_flags_constant_only_and_uncoupled_scripts() -> None:
    const_only = analyze_verification_strength(
        "import sympy as sp\nassert 2 + 2 == 4\n",
        r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
    )
    assert const_only.uses_symbolic_math is False
    assert const_only.weak_self_check is True
    assert any("constant arithmetic" in w for w in const_only.warnings)

    uncoupled = analyze_verification_strength(
        (
            "import sympy as sp\n"
            "p, q = sp.symbols('p q', positive=True)\n"
            "assert sp.simplify((p + q)**2 - (p**2 + 2*p*q + q**2)) == 0\n"
        ),
        r"T_H(G, M) = \frac{1}{8 \pi G M}",
    )
    assert uncoupled.uses_symbolic_math is True
    assert uncoupled.symbol_overlap == []
    assert uncoupled.weak_self_check is True
    assert any("shares no symbolic variables" in w for w in uncoupled.warnings)

    coupled = analyze_verification_strength(
        (
            "import sympy as sp\n"
            "a = sp.Symbol('a', positive=True)\n"
            "E = -sp.pi**2 / (720 * a**3)\n"
            "assert sp.simplify(-sp.diff(E, a) + sp.pi**2 / (240 * a**4)) == 0\n"
        ),
        r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
    )
    assert coupled.uses_symbolic_math is True
    assert "a" in coupled.symbol_overlap
    assert coupled.weak_self_check is False
    assert coupled.warnings == []


@pytest.mark.unit
def test_apply_verification_strength_sets_trust_levels() -> None:
    weak_art = VerificationArtifact(
        code="import sympy as sp\nassert 2 + 2 == 4\n",
        status="VERIFIED",
    )
    apply_verification_strength(weak_art, r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}")
    assert weak_art.trust_level == "SELF_VERIFIED_WEAK"
    assert weak_art.verification_warnings

    strong_art = VerificationArtifact(
        code="import sympy as sp\na = sp.Symbol('a', positive=True)\nassert sp.limit(1/a, a, sp.oo) == 0\n",
        status="VERIFIED",
    )
    apply_verification_strength(strong_art, r"E(a) = 1/a")
    assert strong_art.trust_level == "SELF_VERIFIED"

    strong_art.adversarial_check = ProverCheckResult(
        prover="sympy",
        engine_used="referee-adversarial-sympy",
        code="import sympy as sp\na = sp.Symbol('a', positive=True)\nassert sp.limit(1/a, a, sp.oo) == 0\n",
        status="VERIFIED",
    )
    apply_verification_strength(strong_art, r"E(a) = 1/a")
    assert strong_art.trust_level == "ADVERSARIALLY_VERIFIED"

    failed_art = VerificationArtifact(code="assert 1 == 2", status="FAILED")
    apply_verification_strength(failed_art)
    assert failed_art.trust_level == "UNVERIFIED"


@pytest.mark.unit
def test_mcts_reward_ranks_adversarial_above_self_above_weak_and_warning() -> None:
    def _prop(status: str, trust: str) -> Proposal:
        return Proposal(
            proposal_id="P1",
            title="Test",
            author_id="theorist",
            author_name="Dr. Emmy Noether",
            physical_regime="Test",
            assumptions=[],
            core_ansatz_latex="E(a) = 1/a",
            steps=[DerivationStep(step_number=1, statement="s", latex="x")],
            limiting_cases=[],
            falsifiable_prediction="p",
            verification=VerificationArtifact(
                code="import sympy as sp\na = sp.Symbol('a')\nassert sp.diff(a**2, a) == 2*a",
                status=status,  # type: ignore[arg-type]
                trust_level=trust,  # type: ignore[arg-type]
            ),
            average_score=8.0,
        )

    r_adv = compute_proposal_reward(_prop("VERIFIED", "ADVERSARIALLY_VERIFIED"))
    r_self = compute_proposal_reward(_prop("VERIFIED", "SELF_VERIFIED"))
    r_weak = compute_proposal_reward(_prop("VERIFIED", "SELF_VERIFIED_WEAK"))
    r_warn = compute_proposal_reward(_prop("WARNING", "SELF_VERIFIED_WEAK"))
    r_fail = compute_proposal_reward(_prop("FAILED", "UNVERIFIED"))

    assert r_adv > r_self > r_weak > r_warn > r_fail


@pytest.mark.unit
def test_report_markdown_renders_trust_level_warnings_and_adversarial_check() -> None:
    verif = VerificationArtifact(
        code="import sympy as sp\na = sp.Symbol('a', positive=True)\nassert sp.limit(1/a, a, sp.oo) == 0\n",
        status="VERIFIED",
        trust_level="ADVERSARIALLY_VERIFIED",
        verification_warnings=["Example advisory note."],
        adversarial_check=ProverCheckResult(
            prover="sympy",
            engine_used="referee-adversarial-sympy",
            code="import sympy as sp\na = sp.Symbol('a', positive=True)\nassert (1/a).subs(a, 2) == sp.Rational(1, 2)\n",
            status="VERIFIED",
            stdout="ADVERSARIAL_OK",
            duration_ms=12.5,
        ),
    )
    report = DualFormatReport(
        title="Test Report",
        winning_proposal_id="P1",
        contributors=["Dr. Emmy Noether"],
        generations_completed=1,
        total_llm_calls_used=4,
        ste100_plain_english_markdown="Plain summary.",
        technical_paper_markdown="Technical paper.",
        final_verification=verif,
    )
    md = report.to_combined_markdown()
    assert "`VERIFIED` · `ADVERSARIALLY_VERIFIED`" in md
    assert "Verification Warnings:" in md
    assert "Example advisory note." in md
    assert "Adversarial Referee Independent Check" in md
    assert "ADVERSARIAL_OK" in md
