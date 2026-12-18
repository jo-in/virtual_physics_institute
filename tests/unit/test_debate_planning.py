"""Unit tests for dynamic Phase 3 debate pair planning (_plan_debate_pairs)."""

from __future__ import annotations

import pytest

from backend.orchestrator import DeliberationSession
from backend.schemas import (
    DerivationStep,
    LLMConfig,
    Proposal,
    StepCritique,
    VerificationArtifact,
    VerificationStatus,
)


def _prop(
    pid: str,
    author_id: str,
    status: VerificationStatus = "VERIFIED",
    pruned: bool = False,
) -> Proposal:
    return Proposal(
        proposal_id=pid,
        title=f"Proposal {pid}",
        author_id=author_id,
        author_name=author_id,
        generation=1,
        physical_regime="3+1D QED",
        assumptions=["Parallel plates"],
        core_ansatz_latex="E = -1/a^3",
        steps=[DerivationStep(step_number=1, statement="Mode sum", latex="k_z = n*pi/a")],
        limiting_cases=["a -> inf"],
        falsifiable_prediction="F/A ~ a^-4",
        verification=VerificationArtifact(code="assert 1 == 1", status=status),
        pruned=pruned,
    )


@pytest.mark.unit
def test_plan_debate_pairs_benchmark_round1_uses_blueprint() -> None:
    session = DeliberationSession(
        problem="Derive SU(N) k-string scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=25,
        pace_seconds=0.0,
        persist_initial=False,
    )
    session.proposals = [
        _prop("P1", "theorist", "VERIFIED"),
        _prop("P2", "computational", "VERIFIED"),
        _prop("P3", "phenomenologist", "FAILED"),
        _prop("P4", "scholar_1", "VERIFIED"),
    ]
    pairs = session._plan_debate_pairs(round_number=1)
    expected = [
        (ct["reviewer_id"], ct["target_proposal_id"])
        for ct in session._blueprint["critiques"]
    ]
    assert [(rev_id, prop.proposal_id) for rev_id, prop, _ in pairs] == expected


@pytest.mark.unit
def test_plan_debate_pairs_live_and_round2_are_dynamic_and_avoid_self_review() -> None:
    session = DeliberationSession(
        problem="Derive Casimir energy between parallel plates in 3+1D",
        scenario_key="custom",
        budget_per_agent=25,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        persist_initial=False,
    )
    session.proposals = [
        _prop("P1", "theorist", "VERIFIED"),
        _prop("P2", "computational", "FAILED"),
        _prop("P4", "scholar_1", "VERIFIED"),
        _prop("P5", "phenomenologist", "VERIFIED", pruned=True),
    ]

    r1_pairs = session._plan_debate_pairs(round_number=1)
    assert len(r1_pairs) == 3
    for rev_id, target, _ in r1_pairs:
        assert rev_id != target.author_id
        assert not target.pruned
    # First pair prioritizes VERIFIED proposal over FAILED P2.
    assert r1_pairs[0][1].verification.status == "VERIFIED"

    # Simulate round 1 critiques from referee->P1, scholar_1->P1, scholar_2->P1.
    for idx, (rev_id, target, _ct) in enumerate(r1_pairs):
        session.critiques.append(
            StepCritique(
                critique_id=f"C-G1-R1-{idx+1}",
                generation=1,
                round_number=1,
                reviewer_id=rev_id,
                reviewer_name=rev_id,
                target_proposal_id=target.proposal_id,
                target_step_number=1,
                severity="MAJOR",
                objection="Round 1 objection",
                resolved=False,
            )
        )

    r2_pairs = session._plan_debate_pairs(round_number=2)
    assert len(r2_pairs) == 3
    for rev_id, target, _ in r2_pairs:
        assert rev_id != target.author_id
        # Referee and scholar_2 already critiqued P1 in R1, so R2 rotates to P4 or P2.
        if rev_id in {"referee", "scholar_2"}:
            assert target.proposal_id != "P1"


@pytest.mark.unit
def test_plan_debate_pairs_respects_exhausted_reviewer_budget() -> None:
    session = DeliberationSession(
        problem="Derive Casimir energy between parallel plates in 3+1D",
        scenario_key="custom",
        budget_per_agent=5,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        persist_initial=False,
    )
    session.proposals = [
        _prop("P1", "theorist", "VERIFIED"),
        _prop("P2", "computational", "VERIFIED"),
    ]
    # Exhaust referee exploratory budget (closing_reserve=1).
    for i in range(4):
        session.budget.consume("referee", "formalize_and_verify", 1, f"burn-{i}")

    pairs = session._plan_debate_pairs(round_number=1)
    assert all(rev_id != "referee" for rev_id, _, _ in pairs)
    assert len(pairs) >= 1
