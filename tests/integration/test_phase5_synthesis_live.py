"""Integration tests for Group E (Phase 5 custom-live synthesis isolation & grounded sign-offs)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.orchestrator import DeliberationSession
from backend.schemas import (
    DerivationStep,
    LLMConfig,
    PhaseId,
    Proposal,
    StepCritique,
    VerificationArtifact,
)

CASIMIR_PROBLEM = "Derive the Casimir energy per unit area between parallel conducting plates in 3+1D."


def _live_custom_session(**kwargs: Any) -> DeliberationSession:
    params: dict[str, Any] = {
        "problem": CASIMIR_PROBLEM,
        "scenario_key": "custom",
        "budget_per_agent": 25,
        "max_generations": 1,
        "search_mode": "standard",
        "llm_config": LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-key"),
        "pace_seconds": 0.0,
    }
    params.update(kwargs)
    return DeliberationSession(**params)


def _casimir_proposal(pid: str = "P1") -> Proposal:
    return Proposal(
        proposal_id=pid,
        title="Zeta-Regularized Casimir Plate Energy",
        author_id="theorist",
        author_name="Dr. Emmy Noether",
        generation=1,
        physical_regime="3+1D QED between parallel PEC plates",
        assumptions=["Dirichlet/PEC plates at separation a"],
        core_ansatz_latex=r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
        steps=[
            DerivationStep(
                step_number=1,
                statement="Regularize mode sum via zeta(-3) = 1/120.",
                latex=r"\zeta(-3) = \frac{1}{120}",
            )
        ],
        limiting_cases=["a -> infinity yields zero vacuum shift"],
        falsifiable_prediction="Force per unit area -pi^2 hbar c / (240 a^4).",
        verification=VerificationArtifact(
            code="import sympy as sp\nassert sp.zeta(-3) == sp.Rational(1, 120)\nprint('CASIMIR_OK')",
            status="VERIFIED",
            stdout="CASIMIR_OK",
        ),
        average_score=9.2,
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_e1_custom_live_phase5_verifies_winner_and_never_falls_back_to_qcd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session()
    session.proposals = [_casimir_proposal("P1")]
    session.winning_proposal_id = "P1"
    session.phase = PhaseId.REFEREE_GATE_VOTE

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Dr. Vera Rubin" in system_prompt or "Dr. Emmy Noether" in system_prompt:
            raise RuntimeError("drafting endpoint down")
        if "Dr. Lev Landau" in system_prompt:
            return json.dumps({"verified": True, "summary": "SymPy check passed."})
        return json.dumps({"approved": True, "caveats": []})

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session._run_phase5_synthesize_and_publish()

    assert session.phase == PhaseId.COMPLETED
    assert session.report is not None
    assert session.report.final_verification_subject == "P1"
    assert session.report.final_verification.status == "VERIFIED"
    assert "Part I (ASD-STE100) was assembled from session state" in session.report.final_verification_caveat
    assert "Part II (Technical Paper) was assembled from session state" in session.report.final_verification_caveat

    combined = session.report.to_combined_markdown()
    assert "Casimir" in combined
    assert "Zeta-Regularized Casimir Plate Energy" in combined
    for forbidden in ("k-string", "Douglas-Shenker", "Casimir-Sine", "Page curve", "Bekenstein"):
        assert forbidden not in combined


@pytest.mark.asyncio
@pytest.mark.integration
async def test_e2_phase5_computational_and_referee_signoffs_receive_context_and_surface_caveats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session()
    session.proposals = [_casimir_proposal("P1")]
    session.winning_proposal_id = "P1"
    session.critiques = [
        StepCritique(
            critique_id="C-G1-R1-1",
            generation=1,
            round_number=1,
            reviewer_id="referee",
            reviewer_name="Dr. Wolfgang Pauli",
            target_proposal_id="P1",
            target_step_number=1,
            severity="MAJOR",
            objection="Check finite-conductivity corrections at small a.",
            resolved=False,
        )
    ]
    session.phase = PhaseId.REFEREE_GATE_VOTE

    comp_prompts: list[str] = []
    referee_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Dr. Lev Landau" in system_prompt:
            comp_prompts.append(user_prompt)
            return json.dumps(
                {"verified": True, "summary": "SymPy confirmed zeta(-3)=1/120 exactly."}
            )
        if "Dr. Vera Rubin" in system_prompt:
            return json.dumps(
                {
                    "ste100_markdown": (
                        "### 1. What Problem We Studied\n"
                        "Two flat metal plates attract in empty space.\n"
                    )
                }
            )
        if "Dr. Emmy Noether" in system_prompt:
            return json.dumps(
                {
                    "title": "Casimir Energy Between Parallel Conducting Plates",
                    "technical_paper_markdown": (
                        "### Abstract\n"
                        "We derive $$\\mathcal{E}(a) = -\\frac{\\pi^2 \\hbar c}{720 a^3}$$.\n"
                    ),
                }
            )
        referee_prompts.append(user_prompt)
        return json.dumps(
            {
                "approved": True,
                "caveats": ["Assumes zero-temperature PEC plates; finite conductivity neglected."],
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session._run_phase5_synthesize_and_publish()

    assert len(comp_prompts) == 1
    assert "VERIFIED" in comp_prompts[0]
    assert "CASIMIR_OK" in comp_prompts[0]
    assert session.agents["computational"].last_speech == "SymPy confirmed zeta(-3)=1/120 exactly."

    assert len(referee_prompts) == 1
    assert "Two flat metal plates attract in empty space." in referee_prompts[0]
    assert "Casimir Energy Between Parallel Conducting Plates" in referee_prompts[0]
    assert "VERIFIED" in referee_prompts[0]
    assert "Check finite-conductivity corrections" in referee_prompts[0]

    assert session.report is not None
    caveat_text = "Assumes zero-temperature PEC plates; finite conductivity neglected."
    assert caveat_text in session.report.final_verification_caveat
    assert caveat_text in session.report.technical_paper_markdown
    assert caveat_text in session.report.to_combined_markdown()

    signoff_events = [e for e in session.events if e.event_type == "manuscript_signed_off"]
    assert len(signoff_events) == 1
    assert signoff_events[0].payload["caveats"] == [caveat_text]
