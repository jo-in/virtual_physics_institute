"""Integration tests for Group C (Phase 3 dynamic multi-round adversarial debate)."""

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


def _casimir_proposal(pid: str, author_id: str, author_name: str, title: str) -> Proposal:
    return Proposal(
        proposal_id=pid,
        title=title,
        author_id=author_id,
        author_name=author_name,
        generation=1,
        physical_regime="3+1D QED between parallel plates",
        assumptions=["Dirichlet/PEC plates at separation a"],
        core_ansatz_latex=r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
        steps=[
            DerivationStep(
                step_number=1,
                statement="Quantize transverse waveguide modes.",
                latex=r"\omega_{n,k_\perp} = c \sqrt{k_\perp^2 + (n\pi/a)^2}",
            ),
            DerivationStep(
                step_number=2,
                statement="Regularize mode sum via analytic zeta continuation.",
                latex=r"\zeta(-3) = \frac{1}{120}",
            ),
        ],
        limiting_cases=["a -> infinity yields zero vacuum shift"],
        falsifiable_prediction="Attractive force per unit area -pi^2 hbar c / (240 a^4).",
        verification=VerificationArtifact(
            code="import sympy as sp\nassert sp.zeta(-3) == sp.Rational(1, 120)",
            status="VERIFIED",
        ),
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase3_live_multi_round_debate_is_dynamic_and_passes_prior_critiques(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session(budget_per_agent=25)
    session.phase = PhaseId.FORMALIZE_VERIFY
    session.proposals = [
        _casimir_proposal("P1", "theorist", "Dr. Emmy Noether", "Zeta Casimir Framework"),
        _casimir_proposal("P2", "computational", "Dr. Lev Landau", "Heat-Kernel Casimir Expansion"),
        _casimir_proposal("P4", "scholar_1", "Maya Lin", "Worldline Casimir Path Integral"),
    ]

    critique_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            return json.dumps({"rebuttal": "Boundary UV cutoff verified.", "resolved": True})
        critique_prompts.append(user_prompt)
        return json.dumps(
            {
                "target_step_number": 2,
                "severity": "MINOR",
                "objection": "Verify exponential cutoff independence in step 2.",
                "suggested_fix_latex": r"\sum_n f(\omega_n / \Lambda)",
                "rebuttal": "Cutoff terms cancel via Euler-Maclaurin.",
                "resolved": False,
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    assert session.phase == PhaseId.ADVERSARIAL_DEBATE
    assert len(session.critiques) == 6  # 2 rounds x 3 pairs for B=25
    assert any(c.round_number == 2 for c in session.critiques)
    assert any(c.target_proposal_id != "P1" for c in session.critiques)

    prop_authors = {p.proposal_id: p.author_id for p in session.proposals}
    for c in session.critiques:
        assert c.reviewer_id != prop_authors[c.target_proposal_id]

    r2_prompts = [p for p in critique_prompts if "Prior Critiques" in p]
    assert r2_prompts
    assert all("do not repeat earlier objections" in p for p in r2_prompts)

    serialized = json.dumps([c.model_dump() for c in session.critiques])
    for forbidden in ("k-string", "Douglas-Shenker", "Page curve", "Bekenstein"):
        assert forbidden not in serialized


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase3_live_honors_llm_severity_and_post_call_speech(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session(budget_per_agent=10)  # 1 round
    session.phase = PhaseId.FORMALIZE_VERIFY
    session.proposals = [
        _casimir_proposal("P1", "theorist", "Dr. Emmy Noether", "Zeta Casimir Framework"),
        _casimir_proposal("P2", "computational", "Dr. Lev Landau", "Heat-Kernel Casimir Expansion"),
    ]

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            return json.dumps(
                {
                    "rebuttal": "Added explicit finite-conductivity plasma cutoff.",
                    "resolved": True,
                }
            )
        if "Dr. Wolfgang Pauli" in system_prompt:
            return json.dumps(
                {
                    "target_step_number": 1,
                    "severity": "FATAL",
                    "objection": "PEC boundary breaks down above plasma frequency.",
                    "suggested_fix_latex": r"\omega \ll \omega_p",
                    "rebuttal": "Pending.",
                    "resolved": False,
                }
            )
        # Invalid severity "EXTREME" should fall back to default severity while keeping valid fields.
        return json.dumps(
            {
                "target_step_number": 2,
                "severity": "EXTREME",
                "objection": "Check finite-temperature Matsubara zero mode.",
                "suggested_fix_latex": r"T \to 0",
                "rebuttal": "Pending.",
                "resolved": False,
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    pauli_crit = next(c for c in session.critiques if c.reviewer_id == "referee")
    assert pauli_crit.severity == "FATAL"
    assert pauli_crit.objection == "PEC boundary breaks down above plasma frequency."
    assert pauli_crit.rebuttal == "Added explicit finite-conductivity plasma cutoff."
    assert pauli_crit.resolved is True

    other_crit = next(c for c in session.critiques if c.reviewer_id != "referee")
    assert other_crit.severity == "SYNTHESIS_IDEA"
    assert other_crit.objection == "Check finite-temperature Matsubara zero mode."

    podium_moves = [
        e
        for e in session.events
        if e.event_type == "agent_moved" and e.payload.get("zone") == "podium"
    ]
    speeches = [e.payload.get("speech", "") for e in podium_moves]
    assert "Auditing target proposal steps..." in speeches
    assert "Drafting technical rebuttal..." in speeches
    assert "PEC boundary breaks down above plasma frequency." in speeches
    assert "Added explicit finite-conductivity plasma cutoff." in speeches


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase3_custom_live_skips_critique_when_reviewer_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session(budget_per_agent=10)
    session.phase = PhaseId.FORMALIZE_VERIFY
    session.proposals = [
        _casimir_proposal("P1", "theorist", "Dr. Emmy Noether", "Zeta Casimir Framework"),
        _casimir_proposal("P2", "computational", "Dr. Lev Landau", "Heat-Kernel Casimir Expansion"),
    ]

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Dr. Wolfgang Pauli" in system_prompt:
            raise RuntimeError("referee endpoint down")
        if "Return JSON: {rebuttal, resolved}" in user_prompt:
            return json.dumps({"rebuttal": "Rebuttal ok.", "resolved": False})
        return json.dumps(
            {
                "target_step_number": 1,
                "severity": "MINOR",
                "objection": "Valid scholar objection.",
                "suggested_fix_latex": "",
                "rebuttal": "Pending.",
                "resolved": False,
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    assert any(e.event_type == "llm_fallback" and e.payload["agent_id"] == "referee" for e in session.events)
    assert all(c.reviewer_id != "referee" for c in session.critiques)
    assert len(session.critiques) >= 1
