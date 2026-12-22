"""Integration tests for WS-6: 3-tier hard physics oracles, compute-heavy budget rebalancing, and skip_ste100."""

from __future__ import annotations

import json

import pytest

from backend.budget import compute_budget_allocation
from backend.evals import (
    HARD_EVAL_CASES,
    EvalSubmission,
    get_eval_case,
    grade_submission,
)
from backend.evals.__main__ import main as eval_cli_main
from backend.orchestrator import DeliberationSession
from backend.schemas import (
    DEFAULT_ROSTER,
    ArxivPaper,
    DerivationStep,
    LLMConfig,
    PhaseId,
    Proposal,
    VerificationArtifact,
)


async def _no_arxiv(_problem: str, _max_results: int) -> list[ArxivPaper]:
    return []


@pytest.mark.integration
def test_all_nine_hard_benchmark_oracles_pass_in_real_sandbox() -> None:
    assert len(HARD_EVAL_CASES) == 9
    for cid, case in HARD_EVAL_CASES.items():
        smoke = case.smoke_payload
        steps_text = "\n".join(
            f"{s['statement']} {s['latex']}" for s in smoke.get("steps", [])
        )
        sub = EvalSubmission(
            title=str(smoke["title"]),
            core_ansatz_latex=str(smoke["core_ansatz_latex"]),
            sympy_code=str(smoke["sympy_code"]),
            steps_text=steps_text,
            limiting_cases=list(smoke.get("limiting_cases", [])),
            falsifiable_prediction=str(smoke.get("falsifiable_prediction", "")),
        )
        outcome = grade_submission(case, sub, timeout_seconds=15.0)
        assert outcome.symbolic_oracle_status == "PASSED", (
            f"{cid} oracle failed: {outcome.symbolic_oracle_detail}"
        )
        assert outcome.ground_truth_passed is True, (
            f"{cid} failed ground truth: {outcome.criterion_results}"
        )


@pytest.mark.integration
def test_tier3_numeric_oracle_rejects_wrong_anharmonic_eigenvalue() -> None:
    case = get_eval_case("anharmonic_oscillator_e0_numeric")
    # Harmonic oscillator value 0.5 is wrong for lambda=0.5 (true E0 ~ 0.696176)
    wrong_sub = EvalSubmission(
        title="Unperturbed Harmonic Approximation",
        steps_text="Zeroth-order perturbation theory gives E0 = 0.5.",
        sympy_code=(
            "import sympy as sp\n"
            "RESULT_EXPR = sp.Rational(1, 2)\n"
            "assert float(RESULT_EXPR) == 0.5\n"
        ),
    )
    outcome = grade_submission(case, wrong_sub, timeout_seconds=15.0)
    assert outcome.symbolic_oracle_status == "FAILED"
    assert outcome.ground_truth_passed is False


@pytest.mark.asyncio
@pytest.mark.integration
async def test_compute_heavy_budget_policy_and_skip_ste100(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    role_map = {p.agent_id: p.role for p in DEFAULT_ROSTER}
    alloc = compute_budget_allocation(role_map, base_budget_per_agent=12, policy="compute_heavy")
    assert sum(alloc.values()) == 12 * len(DEFAULT_ROSTER)
    assert min(alloc.values()) >= 4
    # Core math/compute/referee roles get strictly more budget than phenomenologist
    assert alloc["theorist"] > alloc["phenomenologist"]
    assert alloc["computational"] > alloc["phenomenologist"]
    assert alloc["referee"] > alloc["phenomenologist"]

    session = DeliberationSession(
        problem="Test compute_heavy and skip_ste100.",
        scenario_key="custom_ws6_budget",
        budget_per_agent=12,
        budget_policy="compute_heavy",
        skip_ste100=True,
        max_scratchpad_turns=0,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-ws6-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_no_arxiv,
    )
    assert session.budget.total_session_capacity == 12 * len(DEFAULT_ROSTER)
    assert session.agents["theorist"].max_calls == alloc["theorist"]
    assert session.agents["phenomenologist"].max_calls == alloc["phenomenologist"]

    # Verify skip_ste100 skips the ASD-STE100 LLM call in Phase 5
    p1 = Proposal(
        proposal_id="P1",
        title="Exact Result",
        author_id="theorist",
        author_name="Dr. Emmy Noether",
        physical_regime="Test",
        assumptions=["A"],
        core_ansatz_latex="E = 1/2",
        steps=[DerivationStep(step_number=1, statement="s", latex="E=1/2")],
        limiting_cases=["L"],
        falsifiable_prediction="F",
        verification=VerificationArtifact(
            code="import sympy as sp\nx = sp.Symbol('x')\nassert sp.diff(x**2, x) == 2*x\n",
            status="VERIFIED",
        ),
        average_score=9.0,
    )
    session.proposals = [p1]
    session.winning_proposal_id = "P1"
    session.phase = PhaseId.REFEREE_GATE_VOTE
    session.converged = True

    ste100_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Return JSON: {ste100_markdown}" in user_prompt:
            ste100_prompts.append(user_prompt)
            return json.dumps({"ste100_markdown": "Should not be called."})
        if "Final Verification Digest:" in user_prompt:
            return json.dumps({"verified": True, "summary": "Verified."})
        if "Return JSON: {title, technical_paper_markdown}" in user_prompt:
            return json.dumps({"title": "Paper", "technical_paper_markdown": "Math paper."})
        return json.dumps({"approved": True, "caveats": []})

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()
    assert session.report is not None
    assert ste100_prompts == []
    assert session.budget.used("phenomenologist") == 0


@pytest.mark.integration
def test_cli_tier_filtering_lists_hard_cases(capsys: pytest.CaptureFixture[str]) -> None:
    rc = eval_cli_main(["--list-cases", "--tier", "tier3_numeric"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "anharmonic_oscillator_e0_numeric" in out
    assert "lane_emden_n3_eddington_root" in out
    assert "schwarzschild_wkb_qnm_l2" in out
    assert "casimir_plates_3d" not in out
