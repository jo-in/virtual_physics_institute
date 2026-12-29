"""Unit tests for reviewer fixes #1 (convergence/relevance), #2 (delimited LaTeX/code blocks), and #3 (partial reports)."""

from __future__ import annotations

import pytest

from backend.budget import BudgetGuard
from backend.llm_provider import (
    PROPOSAL_BLOCK_FIELDS,
    BudgetedLLMClient,
    LLMControlCharError,
    parse_delimited_response,
    validate_no_control_chars,
)
from backend.payloads import coerce_script_assessments
from backend.schemas import (
    DerivationStep,
    DualFormatReport,
    LLMConfig,
    Proposal,
    VerificationArtifact,
)

# ---------------------------------------------------------------------------
# Issue 1: Referee script-relevance coercion & markdown rendering
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue1_coerce_script_assessments_and_report_markdown() -> None:
    raw = [
        {"target_proposal_id": "P1", "tests_claim": False, "rationale": "Only expands (a+b)^2"},
        {"target_proposal_id": "P1", "tests_claim": True, "rationale": "Duplicate ignored"},
        {"target_proposal_id": "P2", "tests_claim": True, "rationale": "Checks neutron decay phase space"},
        {"bad": "entry"},
    ]
    parsed = coerce_script_assessments(raw)
    assert len(parsed) == 2
    assert parsed[0] == {
        "target_proposal_id": "P1",
        "tests_claim": False,
        "rationale": "Only expands (a+b)^2",
    }
    assert parsed[1]["tests_claim"] is True

    verif = VerificationArtifact(
        code="import sympy as sp\na,b=sp.symbols('a b')\nassert sp.expand((a+b)**2)==a**2+2*a*b+b**2",
        status="VERIFIED",
        trust_level="SELF_VERIFIED_WEAK",
        script_tests_claim=False,
        script_relevance_rationale="Only expands (a+b)^2",
    )
    rep = DualFormatReport(
        title="Neutron Lifetime Study",
        winning_proposal_id="P1",
        contributors=["Theory Chair"],
        generations_completed=2,
        total_llm_calls_used=12,
        ste100_plain_english_markdown="Summary.",
        technical_paper_markdown="Paper.",
        final_verification=verif,
        convergence_status="UNCONFIRMED_CONSENSUS",
    )
    md = rep.to_combined_markdown()
    assert "Convergence Status:** Unconfirmed" in md
    assert "Referee Script Relevance:** Flagged — script does NOT test the core physical claim" in md
    assert "Only expands (a+b)^2" in md


# ---------------------------------------------------------------------------
# Issue 2 (Option A): Delimited blocks outside JSON + hardened JSON control checks
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue2_parse_delimited_response_handles_raw_latex_and_code_without_escaping() -> None:
    raw = """
{
  "title": "Neutron Beta Decay Phase-Space Integral",
  "physical_regime": "Low-energy weak interaction",
  "assumptions": ["V-A current"],
  "steps": [
    {"step_number": 1, "statement": "Fermi golden rule", "latex": ""},
    {"step_number": 2, "statement": "Inequality bound", "latex": ""}
  ],
  "limiting_cases": ["m_e -> 0"],
  "falsifiable_prediction": "tau_n approx 879 s"
}
<<<BLOCK:core_ansatz_latex>>>
\\alpha + \\nabla \\cdot \\mathbf{E} \\ni x \\nleq y \\nmid z + \\nu\\alpha + \\frac{\\beta}{\\tau}
<<<END_BLOCK:core_ansatz_latex>>>
<<<BLOCK:step_1_latex>>>
\\Gamma_n = \\frac{G_F^2 |V_{ud}|^2 m_e^5}{2\\pi^3} (1 + 3 g_A^2) f \\ni \\mathbb{R}_{>0}
<<<END_BLOCK:step_1_latex>>>
<<<BLOCK:step_2_latex>>>
\\nu\\beta \\nleq \\tau_n \\nmid 0
<<<END_BLOCK:step_2_latex>>>
<<<BLOCK:sympy_code>>>
import sympy as sp
x = sp.Symbol("x", positive=True)
print("line1\\nline2")
assert sp.simplify(x**2 - x*x) == 0 or x > 0
<<<END_BLOCK:sympy_code>>>
""".replace("\\\\", "\\")

    parsed, blocks = parse_delimited_response(raw, PROPOSAL_BLOCK_FIELDS)
    assert "core_ansatz_latex" in blocks
    assert "sympy_code" in blocks
    assert "step_1_latex" in blocks
    assert "step_2_latex" in blocks
    assert r"\alpha + \nabla" in parsed["core_ansatz_latex"]
    assert r"\ni x \nleq y \nmid z + \nu\alpha + \frac{\beta}{\tau}" in parsed["core_ansatz_latex"]
    assert r"\ni \mathbb{R}_{>0}" in parsed["steps"][0]["latex"]
    assert r"\nu\beta \nleq \tau_n \nmid 0" in parsed["steps"][1]["latex"]
    assert 'print("line1\\nline2")' in parsed["sympy_code"]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_issue2_delimited_call_succeeds_in_single_attempt_no_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    budget = BudgetGuard(agent_ids=["theorist"], max_calls_per_agent=5, closing_reserve=1)
    llm = BudgetedLLMClient(
        config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        budget_guard=budget,
    )
    dispatch_count = 0

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal dispatch_count
        dispatch_count += 1
        assert "<<<BLOCK:field_name>>>" in system_prompt
        return (
            '{"title": "Dirac Equation", "physical_regime": "Relativistic QED"}\n'
            "<<<BLOCK:core_ansatz_latex>>>\n"
            "\\alpha \\cdot \\nabla \\psi \\ni \\phi \\nleq \\nu\\alpha\n"
            "<<<END_BLOCK:core_ansatz_latex>>>\n"
            "<<<BLOCK:sympy_code>>>\n"
            "import sympy as sp\nassert sp.sqrt(4) == 2\n"
            "<<<END_BLOCK:sympy_code>>>"
        )

    monkeypatch.setattr(llm, "_dispatch_provider", _fake_dispatch)
    res = await llm.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="You are a theorist.",
        phase="grounding_and_brainstorm",
        generation=1,
        purpose="Test delimited blocks",
        user_prompt="Derive.",
        fallback_payload={},
        block_fields=PROPOSAL_BLOCK_FIELDS,
        include_step_latex_blocks=True,
    )
    assert dispatch_count == 1
    assert res.fallback_reason is None
    assert r"\alpha \cdot \nabla \psi \ni \phi \nleq \nu\alpha" == res.data["core_ansatz_latex"]


@pytest.mark.unit
@pytest.mark.parametrize(
    "corrupted",
    [
        {"core_ansatz_latex": "x \ni S"},
        {"core_ansatz_latex": "a \nleq b"},
        {"core_ansatz_latex": "p \nmid q"},
        {"core_ansatz_latex": "\nu\\alpha + 1"},
        {"technical_paper_markdown": "Formula $a \nleq b$ here."},
        {"technical_paper_markdown": "Formula $\nu\\alpha$ here."},
    ],
)
def test_issue2_hardened_json_control_char_checks_catch_remaining_latex_gaps(
    corrupted: dict[str, str],
) -> None:
    with pytest.raises(LLMControlCharError):
        validate_no_control_chars(corrupted)


# ---------------------------------------------------------------------------
# Issue 3: Incomplete report markdown banner
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue3_incomplete_report_markdown_marks_incomplete_prominently() -> None:
    verif = VerificationArtifact(code="assert 2 + 2 == 4", status="VERIFIED", trust_level="SELF_VERIFIED")
    rep = DualFormatReport(
        title="Casimir Energy Study",
        winning_proposal_id="P1",
        contributors=["Theory Chair"],
        generations_completed=1,
        total_llm_calls_used=8,
        ste100_plain_english_markdown="Partial summary.",
        technical_paper_markdown="Partial paper.",
        final_verification=verif,
        is_incomplete=True,
        incomplete_notice="Aborted in Phase 4 due to provider 503.",
    )
    md = rep.to_combined_markdown()
    assert md.startswith("# [INCOMPLETE] Casimir Energy Study")
    assert "> **INCOMPLETE REPORT:** Aborted in Phase 4 due to provider 503." in md


def _make_prop(pid: str, score: float, trust: str, *, tests_claim: bool | None = None) -> Proposal:
    return Proposal(
        proposal_id=pid,
        title=f"Proposal {pid}",
        author_id="theorist",
        author_name="Theory Chair",
        generation=2,
        physical_regime="test",
        assumptions=["a1"],
        core_ansatz_latex="E = mc^2",
        steps=[DerivationStep(step_number=1, statement="s", latex="E = mc^2")],
        limiting_cases=["v -> 0"],
        falsifiable_prediction="p",
        average_score=score,
        verification=VerificationArtifact(
            code="assert 1 == 1",
            status="VERIFIED",
            trust_level=trust,  # type: ignore[arg-type]
            script_tests_claim=tests_claim,
        ),
    )
