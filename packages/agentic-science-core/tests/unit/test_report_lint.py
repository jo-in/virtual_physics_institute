"""Unit tests for deterministic Phase-5 report lint, caveat hygiene, and audit prompts."""

from __future__ import annotations

import json
from typing import Any

import pytest
from agentic_science_core.budget import BudgetRecord
from agentic_science_core.llm_provider import LLMCallResult
from agentic_science_core.orchestrator.phases import run_phase5_synthesize_and_publish
from agentic_science_core.orchestrator.prompts import (
    FIRST_PRINCIPLES_SCRIPT_INSTRUCTION,
    build_manuscript_lint_rewrite_prompt,
    build_phase1_proposal_prompt,
    build_phase2_audit_prompt,
    build_repair_patch_prompt,
)
from agentic_science_core.orchestrator.report_lint import (
    has_blocking_lint_issues,
    lint_report_markdown,
    sanitize_caveat_text,
)
from agentic_science_core.orchestrator.session import DeliberationSession
from agentic_science_core.schemas import (
    DerivationStep,
    DualFormatReport,
    LLMConfig,
    Proposal,
    VerificationArtifact,
)
from vpi_physics.plugin import PhysicsDomainPlugin
from vpi_physics.verifiers.coupling import (
    analyze_verification_strength,
    detect_hardcoded_intermediates,
)


@pytest.mark.unit
def test_lint_flags_inline_self_corrections_and_hygiene_defects() -> None:
    dirty_paper = (
        "## 4.2 Second-Order Correction\n"
        r"$$-\left(\frac{18+3}{32}\right)g^2 = -\frac{21}{32} \dots \text{Wait, let us check common denominator:}$$"
        "\n"
        r"Divided by 2: $\frac{9}{16}g^2$? Wait!"
        "\n"
        "Actually, let us re-compute the matrix element.\n"
        r"Rayleigh-Schr\u00f6dinger perturbation theory in the asymptotic asymptotic weak-coupling regime."
    )
    issues = lint_report_markdown(dirty_paper)
    codes = {issue.code for issue in issues}
    assert has_blocking_lint_issues(issues)
    assert "self_correction_wait" in codes
    assert "self_correction_recompute" in codes
    assert "escaped_unicode" in codes
    assert "duplicate_word" in codes


@pytest.mark.unit
def test_lint_ignores_clean_physics_prose_and_code_blocks() -> None:
    clean_paper = (
        "## 1. Introduction\n"
        "We analyze the waiting time distribution and wait time scaling of a quantum oscillator.\n"
        "In natural units $\\hbar = m = \\omega = 1$, the Hamiltonian is:\n"
        "$$H = \\frac{1}{2} p^2 + \\frac{1}{2} x^2 + g x^4 + h x^6$$\n"
        "```python\n"
        "# Wait, this comment is inside a code block and must not trigger prose lint\n"
        "x = 'Rayleigh-Schr\\u00f6dinger'\n"
        "```\n"
        "The ground-state energy is $E_0 = \\frac{1}{2} + \\frac{3}{4}g + \\frac{15}{8}h$.\n"
    )
    issues = lint_report_markdown(clean_paper)
    assert issues == []
    assert not has_blocking_lint_issues(issues)


@pytest.mark.unit
def test_sanitize_caveat_text_decodes_unicode_and_collapses_duplicate_words() -> None:
    raw = (
        r"Rayleigh-Schr\u00f6dinger perturbation theory is valid in the "
        r"asymptotic asymptotic weak-coupling regime."
    )
    cleaned = sanitize_caveat_text(raw)
    assert cleaned == (
        "Rayleigh-Schrödinger perturbation theory is valid in the "
        "asymptotic weak-coupling regime."
    )
    # Control-character escapes must not be decoded into raw control bytes.
    assert sanitize_caveat_text(r"keep \u0007 bell") == r"keep \u0007 bell"


@pytest.mark.unit
def test_prompts_enforce_first_principles_scripts_and_intermediate_checks() -> None:
    p1 = build_phase1_proposal_prompt("Anharmonic oscillator", ["Derive E_0"], [])
    assert FIRST_PRINCIPLES_SCRIPT_INSTRUCTION in p1
    assert "primitive definitions" in p1

    dummy_prop = Proposal(
        proposal_id="P1",
        generation=1,
        author_id="a1",
        author_name="Noether",
        title="Quartic-sextic oscillator",
        core_ansatz_latex="E_0 = 1/2",
        steps=[DerivationStep(step_number=1, statement="Compute x^4", latex=r"\langle 2|x^4|0\rangle")],
        verification=VerificationArtifact(code="import sympy as sp", stderr="AssertionError"),
    )
    repair = build_repair_patch_prompt("{}", dummy_prop)
    assert FIRST_PRINCIPLES_SCRIPT_INSTRUCTION in repair

    audit = build_phase2_audit_prompt([{"proposal_id": "P1", "steps": [], "stdout": "m2=3*sqrt(2)/2"}])
    assert "compare every intermediate expression" in audit
    assert "hardcodes hand-derived intermediate values" in audit

    rewrite = build_manuscript_lint_rewrite_prompt(
        "Oscillator",
        "Wait, let us check...",
        ["[self_correction_wait] Excerpt: Wait, let us check"],
        "RESULT_EXPR = 1/2",
        "m2_x4 = 3*sqrt(2)/2",
    )
    assert "rejected by the pre-publication lint gate" in rewrite
    assert "m2_x4 = 3*sqrt(2)/2" in rewrite


@pytest.mark.unit
async def test_phase5_lint_gate_rewrites_dirty_manuscript_and_sanitizes_caveats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plugin = PhysicsDomainPlugin()
    session = DeliberationSession(
        problem="Derive ground-state energy of H = p^2/2 + x^2/2 + g*x^4 + h*x^6",
        scenario_key="custom",
        llm_config=LLMConfig(provider="openai", model="gpt-5-mini", api_key="sk-test-fake"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    winner = Proposal(
        proposal_id="P-G1-1",
        generation=1,
        author_id=next(iter(session.agents)),
        author_name="Dr. Emmy Noether",
        title="Quartic-Sextic Oscillator",
        core_ansatz_latex=r"E_0 = \frac{1}{2} + \frac{3}{4}g + \frac{15}{8}h",
        steps=[
            DerivationStep(
                step_number=1,
                statement="Matrix elements",
                latex=r"\langle 2|x^4|0\rangle = \frac{3}{\sqrt{2}}",
            )
        ],
        verification=VerificationArtifact(
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            code="import sympy as sp\nprint('m2_x4 = 3*sqrt(2)/2')\n",
            stdout="m2_x4 = 3*sqrt(2)/2\n",
        ),
    )
    session.proposals.append(winner)
    session.winning_proposal_id = winner.proposal_id

    async def _fake_run_verification(*args: Any, **kwargs: Any) -> VerificationArtifact:
        return VerificationArtifact(
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            code="import sympy as sp\nprint('m2_x4 = 3*sqrt(2)/2')\n",
            stdout="m2_x4 = 3*sqrt(2)/2\n",
        )

    monkeypatch.setattr(session, "_run_verification", _fake_run_verification)

    seen_purposes: list[str] = []
    signoff_prompt_captured: dict[str, Any] = {}

    async def _fake_call_agent_json_ex(
        *,
        agent_id: str,
        purpose: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
        **kwargs: Any,
    ) -> LLMCallResult:
        seen_purposes.append(purpose)
        rec = BudgetRecord(
            agent_id=agent_id,
            call_number=len(seen_purposes),
            max_calls=25,
            remaining_calls=24,
            generation=1,
            phase="synthesize_and_publish",
            purpose=purpose,
            provider="openai",
            model="gpt-5-mini",
        )
        if purpose == "Phase-5 Publication Appendix Multi-Prover Sign-off":
            return LLMCallResult(data={"verified": True, "summary": "Verified."}, record=rec)
        if purpose == "Phase-5 Part I ASD-STE100 Plain English Report":
            return LLMCallResult(data={"ste100_markdown": "# Summary\nClean plain English report."}, record=rec)
        if purpose == "Phase-5 Part II Full Technical Physics Paper":
            return LLMCallResult(
                data={
                    "title": "Quartic-Sextic Oscillator",
                    "technical_paper_markdown": (
                        "# Paper\n"
                        "Wait, let us check common denominator: Actually, let us re-compute.\n"
                    ),
                },
                record=rec,
            )
        if purpose == "Phase-5 Part II Lint Rewrite":
            return LLMCallResult(
                data={
                    "title": "Quartic-Sextic Oscillator",
                    "technical_paper_markdown": (
                        "# Paper\n"
                        r"Clean derivation: $\langle 2|x^4|0\rangle = \frac{3}{\sqrt{2}}$."
                        "\n"
                    ),
                },
                record=rec,
            )
        if purpose == "Phase-5 Final Referee Sign-off":
            prefix = "Manuscript Digest: "
            start = user_prompt.index(prefix) + len(prefix)
            end = user_prompt.index("\nConfirm validity boundaries")
            signoff_prompt_captured.update(json.loads(user_prompt[start:end]))
            return LLMCallResult(
                data={
                    "approved": True,
                    "caveats": [
                        r"Rayleigh-Schr\u00f6dinger series is valid in the asymptotic asymptotic regime."
                    ],
                },
                record=rec,
            )
        return LLMCallResult(data=fallback_payload, record=rec)

    monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_call_agent_json_ex)

    await run_phase5_synthesize_and_publish(session)

    assert "Phase-5 Part II Lint Rewrite" in seen_purposes
    assert session.report is not None
    assert "Wait, let us check" not in session.report.technical_paper_markdown
    assert "Rayleigh-Schrödinger" in session.report.technical_paper_markdown
    assert "asymptotic asymptotic" not in session.report.technical_paper_markdown
    # Referee sign-off received full script code, stdout, and cleaned paper text
    assert "m2_x4 = 3*sqrt(2)/2" in signoff_prompt_captured["verified_script_stdout"]
    assert "import sympy as sp" in signoff_prompt_captured["verified_script_code"]
    assert "Clean derivation" in signoff_prompt_captured["technical_paper_excerpt"]
    assert signoff_prompt_captured["manuscript_lint_issues"] == []


@pytest.mark.unit
def test_lint_flags_bare_latex_and_orphan_citations() -> None:
    dirty = (
        "Valid for |g|, |h| \\ll 1, matching Bender and Wu (1969).\n"
        "Proper math $|g|, |h| \\ll 1$ should not trigger.\n"
    )
    issues = lint_report_markdown(dirty)
    codes = {i.code for i in issues}
    assert "bare_latex_command" in codes
    assert "orphan_citation" in codes
    # Adding a References section clears orphan_citation
    with_refs = dirty + "\n## References\n- Bender & Wu (1969), Phys. Rev. 184, 1231.\n"
    codes_with_refs = {i.code for i in lint_report_markdown(with_refs)}
    assert "orphan_citation" not in codes_with_refs
    assert "bare_latex_command" in codes_with_refs


@pytest.mark.unit
def test_detect_hardcoded_intermediates_distinguishes_tautology_from_first_principles() -> None:
    hardcoded_script = (
        "import sympy as sp\n"
        "g, h = sp.symbols('g h', real=True)\n"
        "vev_x4 = sp.Rational(3, 4)\n"
        "vev_x6 = sp.Rational(15, 8)\n"
        "m2_x4 = 3 * sp.sqrt(2) / 2\n"
        "m4_x4 = sp.sqrt(6) / 2\n"
        "RESULT_EXPR = sp.Rational(1, 2) + g * vev_x4 + h * vev_x6\n"
        "assert RESULT_EXPR.subs({g: 0, h: 0}) == sp.Rational(1, 2)\n"
    )
    is_hc, count = detect_hardcoded_intermediates(hardcoded_script)
    assert is_hc is True
    assert count >= 4
    strength = analyze_verification_strength(hardcoded_script, r"E_0 = \frac{1}{2} + \frac{3}{4}g")
    assert any("hardcoded numeric/rational intermediates" in w for w in strength.warnings)

    first_principles_script = (
        "import sympy as sp\n"
        "g, h = sp.symbols('g h', real=True)\n"
        "N = 8\n"
        "a = sp.zeros(N, N)\n"
        "for n in range(1, N):\n"
        "    a[n - 1, n] = sp.sqrt(n)\n"
        "x = (a + a.T) / sp.sqrt(2)\n"
        "x4 = x**4\n"
        "RESULT_EXPR = sp.Rational(1, 2) + g * x4[0, 0]\n"
        "assert RESULT_EXPR.subs({g: 0, h: 0}) == sp.Rational(1, 2)\n"
    )
    is_hc_fp, _ = detect_hardcoded_intermediates(first_principles_script)
    assert is_hc_fp is False
    strength_fp = analyze_verification_strength(
        first_principles_script, r"E_0 = \frac{1}{2} + \frac{3}{4}g"
    )
    assert not any("hardcoded numeric/rational intermediates" in w for w in strength_fp.warnings)


@pytest.mark.unit
def test_combined_markdown_deduplicates_referee_caveats() -> None:
    cav = "Perturbation series is asymptotic."
    report = DualFormatReport(
        title="Oscillator",
        winning_proposal_id="P1",
        contributors=["Dr. Emmy Noether"],
        generations_completed=1,
        total_llm_calls_used=10,
        ste100_plain_english_markdown="# Summary\nClean.",
        technical_paper_markdown=f"# Paper\nBody.\n\n### Referee Sign-Off Caveats\n- {cav}\n",
        final_verification=VerificationArtifact(
            code="assert True", status="VERIFIED", trust_level="SELF_VERIFIED"
        ),
        final_verification_caveat=cav,
    )
    md = report.to_combined_markdown()
    assert md.count(cav) == 1
    assert "> **Caveat:**" not in md
    # Non-referee execution caveat is still shown while referee caveat is deduplicated
    report.final_verification_caveat = f"Part I fallback used. {cav}"
    md2 = report.to_combined_markdown()
    assert md2.count(cav) == 1
    assert "> **Caveat:** Part I fallback used." in md2


@pytest.mark.unit
def test_lint_flags_reevaluating_carefully_scratchwork() -> None:
    snippet = "Re-evaluating carefully:\nThe matrix element is 3/4.\n"
    issues = lint_report_markdown(snippet)
    assert has_blocking_lint_issues(issues)
    assert any(i.code == "self_correction_recompute" for i in issues)


@pytest.mark.unit
@pytest.mark.parametrize("recheck_clears_mismatch", [True, False])
async def test_phase5_referee_mismatch_loop_corrects_once_and_fails_if_unresolved(
    monkeypatch: pytest.MonkeyPatch,
    recheck_clears_mismatch: bool,
) -> None:
    plugin = PhysicsDomainPlugin()
    session = DeliberationSession(
        problem="Derive ground-state energy of H = p^2/2 + x^2/2 + g*x^4 + h*x^6",
        scenario_key="custom",
        llm_config=LLMConfig(provider="openai", model="gpt-5-mini", api_key="sk-test-fake"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    winner = Proposal(
        proposal_id="P-G1-1",
        generation=1,
        author_id=next(iter(session.agents)),
        author_name="Dr. Emmy Noether",
        title="Quartic-Sextic Oscillator",
        core_ansatz_latex=r"E_0 = \frac{1}{2} + \frac{3}{4}g",
        steps=[],
        verification=VerificationArtifact(
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            code="import sympy as sp\nprint('m2_x4 = 3*sqrt(2)/2')\n",
            stdout="m2_x4 = 3*sqrt(2)/2\n",
        ),
    )
    session.proposals.append(winner)
    session.winning_proposal_id = winner.proposal_id

    async def _fake_run_verification(*args: Any, **kwargs: Any) -> VerificationArtifact:
        return VerificationArtifact(
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
            code="import sympy as sp\nprint('m2_x4 = 3*sqrt(2)/2')\n",
            stdout="m2_x4 = 3*sqrt(2)/2\n",
        )

    monkeypatch.setattr(session, "_run_verification", _fake_run_verification)
    seen_purposes: list[str] = []

    async def _fake_call_agent_json_ex(
        *,
        agent_id: str,
        purpose: str,
        user_prompt: str,
        fallback_payload: dict[str, Any],
        **kwargs: Any,
    ) -> LLMCallResult:
        seen_purposes.append(purpose)
        rec = BudgetRecord(
            agent_id=agent_id,
            call_number=len(seen_purposes),
            max_calls=25,
            remaining_calls=24,
            generation=1,
            phase="synthesize_and_publish",
            purpose=purpose,
            provider="openai",
            model="gpt-5-mini",
        )
        if purpose == "Phase-5 Publication Appendix Multi-Prover Sign-off":
            return LLMCallResult(data={"verified": True, "summary": "Verified."}, record=rec)
        if purpose == "Phase-5 Part I ASD-STE100 Plain English Report":
            return LLMCallResult(data={"ste100_markdown": "# Summary\nClean summary."}, record=rec)
        if purpose == "Phase-5 Part II Full Technical Physics Paper":
            return LLMCallResult(
                data={
                    "title": "Quartic-Sextic Oscillator",
                    "technical_paper_markdown": (
                        r"# Paper\nMatrix element $\langle 2|x^4|0\rangle = \frac{3\sqrt{2}}{4}$."
                    ),
                },
                record=rec,
            )
        if purpose == "Phase-5 Final Referee Sign-off":
            return LLMCallResult(
                data={
                    "approved": False,
                    "caveats": ["Asymptotic series only."],
                    "mismatches": ["<2|x^4|0> is 3*sqrt(2)/4 in Part II vs 3*sqrt(2)/2 in script."],
                },
                record=rec,
            )
        if purpose == "Phase-5 Part II Referee Mismatch Correction":
            fixed_text = (
                r"# Paper\nMatrix element $\langle 2|x^4|0\rangle = \frac{3\sqrt{2}}{2}$."
                if recheck_clears_mismatch
                else r"# Paper\nMatrix element $\langle 2|x^4|0\rangle = \frac{3\sqrt{2}}{4}$."
            )
            return LLMCallResult(
                data={"title": "Quartic-Sextic Oscillator", "technical_paper_markdown": fixed_text},
                record=rec,
            )
        if purpose == "Phase-5 Final Referee Re-check":
            return LLMCallResult(
                data={
                    "approved": recheck_clears_mismatch,
                    "caveats": ["Asymptotic series only."],
                    "mismatches": (
                        []
                        if recheck_clears_mismatch
                        else ["<2|x^4|0> still disagrees with script stdout."]
                    ),
                },
                record=rec,
            )
        return LLMCallResult(data=fallback_payload, record=rec)

    monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_call_agent_json_ex)

    await run_phase5_synthesize_and_publish(session)

    assert "Phase-5 Part II Referee Mismatch Correction" in seen_purposes
    assert "Phase-5 Final Referee Re-check" in seen_purposes
    assert session.report is not None
    if recheck_clears_mismatch:
        assert session.report.final_verification.status == "VERIFIED"
        assert r"\frac{3\sqrt{2}}{2}" in session.report.technical_paper_markdown
    else:
        assert session.report.final_verification.status == "FAILED"
        assert session.report.final_verification.trust_level == "UNVERIFIED"
        assert session.converged is False
        assert "script-vs-derivation mismatches" in session.report.final_verification.stderr


