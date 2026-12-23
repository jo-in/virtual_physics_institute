"""Integration tests: live providers never substitute canned preset data and fail cleanly on repeated errors."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from backend.orchestrator import DeliberationSession, PhaseExecutionError
from backend.schemas import ArxivPaper, LLMConfig, PhaseId

VALID_SIMPLE_SYMPY = (
    "import sympy as sp\n"
    "x = sp.Symbol('x', positive=True)\n"
    "assert sp.simplify(sp.diff(x**2, x) - 2*x) == 0\n"
    "print('OK')\n"
)


def _live_proposal_json(title: str) -> str:
    return json.dumps(
        {
            "title": title,
            "physical_regime": "Test regime",
            "assumptions": ["Exact symmetry"],
            "core_ansatz_latex": r"f(x) = x^2",
            "steps": [
                {"step_number": 1, "statement": "Differentiate ansatz.", "latex": r"f'(x) = 2x"}
            ],
            "limiting_cases": ["x -> 0 gives 0"],
            "falsifiable_prediction": "Slope is 2x.",
            "sympy_code": VALID_SIMPLE_SYMPY,
            "cadabra_code": "",
            "lean4_code": "",
        }
    )


def _fake_papers() -> list[ArxivPaper]:
    return [
        ArxivPaper(
            arxiv_id="2501.00001",
            title="Test Reference",
            authors=["A. Physicist"],
            published="2025-01-01",
            primary_category="hep-th",
            summary="Reference constraint.",
            key_constraint="",
            url="https://arxiv.org/abs/2501.00001",
        )
    ]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_default_qcd_project_all_401_fails_run_with_zero_canned_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reproduces Feedback #1: 401 on default qcd_k_string must fail, never produce canned VERIFIED results."""
    async def _noop_dns(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr("backend.llm_provider.assert_endpoint_resolves_safely", _noop_dns)

    def _always_401(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"type": "authentication_error", "message": "invalid api key"}},
            request=request,
        )

    async def _fake_arxiv(_problem: str, _max_results: int = 4) -> list[ArxivPaper]:
        return _fake_papers()

    async with httpx.AsyncClient(transport=httpx.MockTransport(_always_401)) as http_client:
        session = DeliberationSession(
            problem="Derive SU(N) k-string tension scaling",
            scenario_key="qcd_k_string",
            budget_per_agent=10,
            max_generations=2,
            search_mode="mcts",
            mcts_rollouts=2,
            llm_config=LLMConfig(
                provider="anthropic",
                model="claude-sonnet-5-6",
                api_key="sk-ant-invalid",
            ),
            pace_seconds=0.0,
            arxiv_fetcher=_fake_arxiv,
        )
        session.llm._http_client = http_client

        assert session.is_preset_scenario is False
        with pytest.raises(PhaseExecutionError, match="HTTP 401"):
            await session.run_all()

    assert session.converged is False
    assert session.proposals == []
    assert session.report is None
    assert session.budget.cost_summary()["total_tokens"] == 0
    assert len(session.live_llm_failures) >= 1


@pytest.mark.asyncio
@pytest.mark.integration
async def test_default_qcd_project_phase4_all_401_fails_instead_of_canned_ballots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When live Phase 4 voting fails with 401, never substitute canned 8.9/9.4 rubric scores."""
    async def _fake_arxiv(_problem: str, _max_results: int = 4) -> list[ArxivPaper]:
        return _fake_papers()

    session = DeliberationSession(
        problem="Derive SU(N) k-string tension scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=15,
        max_generations=1,
        search_mode="standard",
        llm_config=LLMConfig(provider="anthropic", model="claude-sonnet-5-6", api_key="sk-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_fake_arxiv,
    )

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

    async def _dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Propose an independent physics derivation graph" in user_prompt:
            return _live_proposal_json("Live Proposal")
        if user_prompt.startswith("Verification Digest:"):
            return json.dumps(
                {
                    "fatal_flags": [],
                    "summary": "Audit passed.",
                    "suspicious_proposal_ids": [],
                    "adversarial_checks": [],
                }
            )
        if "Return JSON: {target_step_number, severity," in user_prompt:
            return json.dumps(
                {
                    "target_step_number": 1,
                    "severity": "MINOR",
                    "objection": "Check domain.",
                    "suggested_fix_latex": r"x > 0",
                    "rebuttal": "",
                    "resolved": False,
                }
            )
        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            return json.dumps({"rebuttal": "Confirmed x > 0.", "resolved": True})
        if "Score ONLY these non-self proposals:" in user_prompt:
            raise httpx.HTTPStatusError(
                "unauthorized",
                request=req,
                response=httpx.Response(401, request=req),
            )
        raise AssertionError(f"Unexpected prompt: {user_prompt[:120]}")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _dispatch)
    await session.advance_one_phase()  # Phase 1
    await session.advance_one_phase()  # Phase 2
    await session.advance_one_phase()  # Phase 3

    with pytest.raises(PhaseExecutionError):
        await session.advance_one_phase()  # Phase 4 must fail, not inject default_ballot

    assert session.votes == []
    assert session.converged is False


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_live_preset_project_single_failure_surfaces_in_final_report_caveat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On a seeded project with a live provider, a single transient failure is disclosed in the final caveat and zero QCD blueprint data bleeds in."""
    async def _fake_arxiv(_problem: str, _max_results: int = 4) -> list[ArxivPaper]:
        return _fake_papers()

    session = DeliberationSession(
        problem="Custom question typed on seeded project: derive 1D harmonic oscillator ground state.",
        scenario_key="qcd_k_string",
        budget_per_agent=15,
        max_generations=1,
        search_mode="standard",
        llm_config=LLMConfig(provider="anthropic", model="claude-sonnet-5-6", api_key="sk-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_fake_arxiv,
    )

    async def _dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Propose an independent physics derivation graph" in user_prompt:
            if "Dr. Lev Landau" in system_prompt:
                raise RuntimeError("transient upstream error")
            return _live_proposal_json("Harmonic Oscillator Live Ansatz")
        if user_prompt.startswith("Verification Digest:"):
            return json.dumps(
                {
                    "fatal_flags": [],
                    "summary": "Verified harmonic oscillator check.",
                    "suspicious_proposal_ids": [],
                    "adversarial_checks": [],
                }
            )
        if "Return JSON: {target_step_number, severity," in user_prompt:
            return json.dumps(
                {
                    "target_step_number": 1,
                    "severity": "MINOR",
                    "objection": "Confirm normalization.",
                    "suggested_fix_latex": r"\psi_0(x) \propto e^{-x^2/2}",
                    "rebuttal": "",
                    "resolved": False,
                }
            )
        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            return json.dumps({"rebuttal": "Normalized.", "resolved": True})
        if "Score ONLY these non-self proposals:" in user_prompt:
            ballots = [
                {
                    "target_proposal_id": pid,
                    "mathematical_consistency": 8.5,
                    "limiting_case_recovery": 8.5,
                    "empirical_compatibility": 8.5,
                    "falsifiability": 8.5,
                    "rationale": f"Scored {pid}",
                }
                for pid in ("P1", "P3", "P4")
                if f"'{pid}'" in user_prompt
            ]
            return json.dumps({"ballots": ballots})
        if user_prompt.startswith("Final Verification Digest:"):
            return json.dumps({"verified": True, "summary": "Verified."})
        if "Return JSON: {ste100_markdown}" in user_prompt:
            return json.dumps({"ste100_markdown": "### Summary\nGround state verified."})
        if "Return JSON: {title, technical_paper_markdown}" in user_prompt:
            return json.dumps(
                {
                    "title": "1D Harmonic Oscillator Ground State",
                    "technical_paper_markdown": "### Abstract\nLive oscillator derivation.",
                }
            )
        if "Manuscript Digest:" in user_prompt:
            return json.dumps({"approved": True, "caveats": []})
        raise AssertionError(f"Unexpected prompt: {user_prompt[:120]}")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _dispatch)
    await session.run_all()

    assert session.phase == PhaseId.COMPLETED
    assert session.report is not None
    md = session.report.to_combined_markdown()
    assert "Douglas-Shenker" not in md
    assert "Casimir-Sine" not in md
    assert "1 live LLM call(s) failed during this session" in session.report.final_verification_caveat
    assert "Caveat:" in md
