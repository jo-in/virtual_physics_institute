"""Integration tests for Issues #1 (honest convergence + referee relevance) and #3 (partial work & idempotent resume)."""

from __future__ import annotations

import json

import pytest

from backend.orchestrator import DeliberationSession
from backend.orchestrator.session import PhaseExecutionError
from backend.schemas import (
    DerivationStep,
    LLMConfig,
    PhaseId,
    Proposal,
    VerificationArtifact,
)


def _live_session() -> DeliberationSession:
    return DeliberationSession(
        problem="Compute the neutron beta-decay lifetime tau_n from Fermi theory.",
        budget_per_agent=10,
        max_generations=2,
        search_mode="standard",
        pace_seconds=0.0,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
    )


def _seed_irrelevant_proposal(session: DeliberationSession, pid: str = "P1", gen: int = 2) -> Proposal:
    prop = Proposal(
        proposal_id=pid,
        title="Neutron Lifetime via Unrelated Algebra",
        author_id="theorist",
        author_name="Dr. Emmy Noether",
        generation=gen,
        physical_regime="Low-energy weak decay",
        assumptions=["V-A current"],
        core_ansatz_latex=r"\tau_n^{-1} = \frac{G_F^2 |V_{ud}|^2 m_e^5}{2\pi^3}(1+3g_A^2)f",
        steps=[DerivationStep(step_number=1, statement="Fermi golden rule", latex=r"\Gamma = 1/\tau_n")],
        limiting_cases=["m_e -> 0"],
        falsifiable_prediction="tau_n ~ 879 s",
        verification=VerificationArtifact(
            code="import sympy as sp\na, b = sp.symbols('a b')\nassert sp.expand((a + b)**2) == a**2 + 2*a*b + b**2",
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
        ),
    )
    session.proposals.append(prop)
    return prop


@pytest.mark.asyncio
@pytest.mark.integration
async def test_issue1_irrelevant_script_cannot_converge_and_referee_relevance_penalizes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_session()
    session.generation = 2
    p1 = _seed_irrelevant_proposal(session, "P1", gen=2)
    p2 = Proposal(
        proposal_id="P2",
        title="Spec-Verified Neutron Decay",
        author_id="phenomenologist",
        author_name="Dr. Chien-Shiung Wu",
        generation=2,
        physical_regime="Low-energy weak decay",
        assumptions=["V-A current"],
        core_ansatz_latex=r"\tau_n = 879\,\mathrm{s}",
        steps=[DerivationStep(step_number=1, statement="Phase space", latex=r"f \approx 1.6887")],
        limiting_cases=["g_A -> 0"],
        falsifiable_prediction="tau_n = 879 s",
        verification=VerificationArtifact(
            code="import sympy as sp\nassert sp.Rational(1, 2) + sp.Rational(1, 2) == 1",
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
        ),
    )
    session.proposals.append(p2)

    # Simulate Referee judging P1's (a+b)^2 script does NOT test the claim, while P2 does.
    p1.verification.script_tests_claim = False
    p1.verification.script_relevance_rationale = "Script only expands (a+b)^2, unrelated to neutron lifetime."
    p2.verification.script_tests_claim = True
    p2.verification.script_relevance_rationale = "Checks phase space scaling."

    async def _high_ballot_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(
            {
                "ballots": [
                    {
                        "target_proposal_id": "P1",
                        "mathematical_consistency": 9.0,
                        "limiting_case_recovery": 9.0,
                        "empirical_compatibility": 9.0,
                        "falsifiability": 9.0,
                        "rationale": "High raw ballot.",
                    },
                    {
                        "target_proposal_id": "P2",
                        "mathematical_consistency": 9.0,
                        "limiting_case_recovery": 9.0,
                        "empirical_compatibility": 9.0,
                        "falsifiability": 9.0,
                        "rationale": "High raw ballot.",
                    },
                ]
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _high_ballot_dispatch)
    await session._run_phase4_referee_gate_and_vote()

    # P1 gets heavy 3.0 gate penalty for tests_claim=False -> 6.0; P2 gets 0.5 for SELF_VERIFIED -> 8.5.
    assert p1.referee_gate_penalty == 3.0
    assert p1.average_score == 6.0
    assert p2.average_score == 8.5
    assert session.winning_proposal_id == "P2"
    # Even though P2 scored 8.5, it is NOT SPEC_VERIFIED -> converged must remain False (UNCONFIRMED_CONSENSUS).
    assert session.converged is False
    assert session.convergence_status == "UNCONFIRMED_CONSENSUS"

    # Once promoted to SPEC_VERIFIED (user-approved Phase 0 spec), convergence becomes True.
    p2.verification.trust_level = "SPEC_VERIFIED"
    conv, status = session.evaluate_convergence(p2)
    assert conv is True
    assert status == "CONVERGED_SPEC_VERIFIED"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_issue3_late_ballot_failure_preserves_partial_report_and_idempotent_resume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_session()
    session.generation = 1
    session.phase = PhaseId.ADVERSARIAL_DEBATE
    _seed_irrelevant_proposal(session, "P1", gen=1)
    # Give P1 a second proposal so all voters have targets
    session.proposals.append(
        Proposal(
            proposal_id="P2",
            title="Alternative Decay Model",
            author_id="phenomenologist",
            author_name="Dr. Chien-Shiung Wu",
            generation=1,
            physical_regime="Weak decay",
            assumptions=["V-A"],
            core_ansatz_latex=r"\Gamma_n \propto G_F^2",
            steps=[DerivationStep(step_number=1, statement="Step 1", latex=r"\Gamma_n")],
            limiting_cases=["m_e -> 0"],
            falsifiable_prediction="tau_n ~ 880 s",
            verification=VerificationArtifact(code="assert 1 == 1", status="VERIFIED", trust_level="SELF_VERIFIED"),
        )
    )

    voted_agents: list[str] = []
    fail_on_third = True

    async def _flaky_ballot_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        # Identify voter from system prompt name
        voter_tag = system_prompt.splitlines()[0]
        if fail_on_third and len(voted_agents) >= 2:
            raise RuntimeError("HTTP 503 provider outage")
        voted_agents.append(voter_tag)
        return json.dumps(
            {
                "ballots": [
                    {
                        "target_proposal_id": "P1",
                        "mathematical_consistency": 8.5,
                        "limiting_case_recovery": 8.5,
                        "empirical_compatibility": 8.5,
                        "falsifiability": 8.5,
                        "rationale": "Solid.",
                    },
                    {
                        "target_proposal_id": "P2",
                        "mathematical_consistency": 8.0,
                        "limiting_case_recovery": 8.0,
                        "empirical_compatibility": 8.0,
                        "falsifiability": 8.0,
                        "rationale": "Reasonable.",
                    },
                ]
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _flaky_ballot_dispatch)

    # First attempt fails partway through Phase 4 after 2 voters already submitted ballots.
    with pytest.raises(PhaseExecutionError):
        await session.advance_one_phase()

    # Phase rolled back to ADVERSARIAL_DEBATE, and partial ballots from the first 2 voters are preserved.
    assert session.phase == PhaseId.ADVERSARIAL_DEBATE
    assert len(voted_agents) == 2
    assert len({v.voter_id for v in session.votes}) == 2

    # mark_failed auto-compiles an INCOMPLETE report without marking phase COMPLETED.
    session.mark_failed("Phase 4 aborted: provider outage")
    assert session.phase == PhaseId.ADVERSARIAL_DEBATE
    assert session.report is not None
    assert session.report.is_incomplete is True
    assert "[INCOMPLETE]" in session.report.to_combined_markdown()

    # Provider recovers; resuming Phase 4 skips the 2 voters who already cast ballots!
    fail_on_third = False
    calls_before_resume = len(voted_agents)
    await session.advance_one_phase()
    assert session.phase == PhaseId.REFEREE_GATE_VOTE
    # Total ballot calls across both attempts equals the roster size (6), NOT 6 + 2!
    assert len(voted_agents) == len(session.agents)
    assert len(voted_agents) - calls_before_resume == len(session.agents) - 2
