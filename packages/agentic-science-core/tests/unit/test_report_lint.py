"""Core domain-independent unit tests for Phase-5 report lint, hygiene, and prompts."""

from __future__ import annotations

import pytest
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
    sanitize_markdown_hygiene,
)
from agentic_science_core.schemas import (
    DerivationStep,
    DualFormatReport,
    Proposal,
    VerificationArtifact,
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
def test_lint_flags_reevaluating_carefully_scratchwork() -> None:
    snippet = "Re-evaluating carefully:\nThe matrix element is 3/4.\n"
    issues = lint_report_markdown(snippet)
    assert has_blocking_lint_issues(issues)
    assert any(i.code == "self_correction_recompute" for i in issues)


@pytest.mark.unit
def test_lint_ignores_clean_physics_prose_code_blocks_and_wrapped_inline_math() -> None:
    clean_paper = (
        "## 1. Introduction\n"
        "We analyze the waiting time distribution and wait time scaling of a quantum oscillator.\n"
        "In natural units $\\hbar = m = \\omega = 1$, the wrapped condition $|g| \\ll\n1$ holds.\n"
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
def test_lint_flags_bare_latex_as_blocking_and_orphan_citations_as_advisory() -> None:
    dirty = (
        "Valid for |g|, |h| \\ll 1, matching Bender and Wu (1969).\n"
        "Proper math $|g|, |h| \\ll 1$ should not trigger.\n"
    )
    issues = lint_report_markdown(dirty)
    codes = {i.code for i in issues}
    assert "bare_latex_command" in codes
    assert "orphan_citation" in codes
    assert has_blocking_lint_issues(issues)

    # Adding a References section clears orphan_citation; bare_latex_command remains blocking.
    with_refs = dirty + "\n## References\n- Bender & Wu (1969), Phys. Rev. 184, 1231.\n"
    codes_with_refs = {i.code for i in lint_report_markdown(with_refs)}
    assert "orphan_citation" not in codes_with_refs
    assert "bare_latex_command" in codes_with_refs


@pytest.mark.unit
def test_lint_per_category_caps_do_not_starve_later_categories() -> None:
    many_waits = "\n".join(f"Line {i}: Wait, let us check." for i in range(15))
    text = many_waits + "\n" + r"Rayleigh-Schr\u00f6dinger with |g| \ll 1."
    issues = lint_report_markdown(text)
    codes = {i.code for i in issues}
    assert "self_correction_wait" in codes
    assert "escaped_unicode" in codes
    assert "bare_latex_command" in codes


@pytest.mark.unit
def test_sanitize_caveat_and_markdown_hygiene() -> None:
    raw = (
        r"Rayleigh-Schr\u00f6dinger perturbation theory is valid in the "
        r"asymptotic asymptotic weak-coupling regime."
    )
    cleaned = sanitize_caveat_text(raw)
    assert cleaned == (
        "Rayleigh-Schrödinger perturbation theory is valid in the "
        "asymptotic weak-coupling regime."
    )
    assert sanitize_caveat_text(r"keep \u0007 bell") == r"keep \u0007 bell"

    md = (
        r"Rayleigh-Schr\u00f6dinger in asymptotic asymptotic limit."
        "\n```python\n"
        r"s = 'keep \u00f6 and repeat repeat in code'"
        "\n```\n"
    )
    cleaned_md = sanitize_markdown_hygiene(md)
    assert "Rayleigh-Schrödinger in asymptotic limit." in cleaned_md
    assert r"s = 'keep \u00f6 and repeat repeat in code'" in cleaned_md


@pytest.mark.unit
def test_prompts_enforce_first_principles_scripts_and_20k_rewrite_budget() -> None:
    p1 = build_phase1_proposal_prompt("Anharmonic oscillator", ["Derive E_0"], [])
    assert FIRST_PRINCIPLES_SCRIPT_INSTRUCTION in p1
    assert "primitive definitions" in p1

    dummy_prop = Proposal(
        proposal_id="P1",
        generation=1,
        author_id="a1",
        author_name="Theory Chair",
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

    long_draft = ("A" * 15000) + "\n## References\n- Ref 1\n"
    rewrite = build_manuscript_lint_rewrite_prompt(
        "Oscillator",
        long_draft,
        ["[self_correction_wait] Excerpt: Wait, let us check"],
        "RESULT_EXPR = 1/2",
        "m2_x4 = 3*sqrt(2)/2",
    )
    assert "rejected by the pre-publication lint gate" in rewrite
    assert "## References" in rewrite


@pytest.mark.unit
def test_combined_markdown_deduplicates_referee_caveats() -> None:
    cav = "Perturbation series is asymptotic."
    report = DualFormatReport(
        title="Oscillator",
        winning_proposal_id="P1",
        contributors=["Theory Chair"],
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
