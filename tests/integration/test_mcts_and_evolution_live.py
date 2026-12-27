"""Integration tests for Group D (context-grounded MCTS, finalist voting, Gen-2 bridge, custom fork isolation)."""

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
        "max_generations": 2,
        "search_mode": "mcts",
        "mcts_rollouts": 2,
        "llm_config": LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-key"),
        "pace_seconds": 0.0,
    }
    params.update(kwargs)
    return DeliberationSession(**params)


def _casimir_proposal(pid: str = "P1", author_id: str = "theorist") -> Proposal:
    return Proposal(
        proposal_id=pid,
        title="Zeta-Regularized Casimir Energy",
        author_id=author_id,
        author_name="Dr. Emmy Noether" if author_id == "theorist" else author_id,
        generation=1,
        physical_regime="3+1D QED between PEC parallel plates",
        assumptions=["Parallel plates at separation a"],
        core_ansatz_latex=r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
        steps=[
            DerivationStep(
                step_number=1,
                statement="Regularize mode sum via analytic zeta continuation.",
                latex=r"\zeta(-3) = \frac{1}{120}",
            )
        ],
        limiting_cases=["a -> infinity yields zero vacuum shift"],
        falsifiable_prediction="Attractive force per unit area -pi^2 hbar c / (240 a^4).",
        verification=VerificationArtifact(
            code="import sympy as sp\nassert sp.zeta(-3) == sp.Rational(1, 120)",
            status="VERIFIED",
            stdout="VERIFIED casimir zeta(-3)=1/120",
        ),
        average_score=9.0,
    )


def _seed_verified_p1(session: DeliberationSession) -> Proposal:
    p1 = _casimir_proposal("P1", "theorist")
    session.proposals = [p1]
    session.winning_proposal_id = "P1"
    session.mcts.ensure_root(session.problem, session._blackboard_dict())
    session.mcts.add_child_checkpoint(
        node_id="N-P1",
        parent_node_id="root",
        branch_label="P1: Zeta-Regularized Casimir Energy",
        proposal=p1,
        author_id="theorist",
        author_name=p1.author_name,
        blackboard_snapshot=session._blackboard_dict(),
        prior_score=0.9,
    )
    session.mcts.backpropagate("N-P1", 0.9)
    return p1


@pytest.mark.asyncio
@pytest.mark.integration
async def test_d1_mcts_referee_scoring_receives_context_and_parses_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session()
    _seed_verified_p1(session)
    session.phase = PhaseId.REFEREE_GATE_VOTE

    referee_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Adversarial Referee" in system_prompt:
            referee_prompts.append(user_prompt)
            return json.dumps(
                {
                    "score": 8.4,
                    "rationale": "Verified zeta(-3) limit; needs finite-T check.",
                }
            )
        return json.dumps(
            {
                "title": "Finite-Temperature Matsubara Casimir Branch",
                "physical_regime": "3+1D QED at temperature T",
                "assumptions": ["Parallel PEC plates"],
                "core_ansatz_latex": r"\mathcal{E}(a,T) = -\frac{\pi^2}{720 a^3} + \mathcal{O}(T^4)",
                "steps": [
                    {"step_number": 1, "statement": "Matsubara sum", "latex": r"\omega_n = 2\pi n T"}
                ],
                "limiting_cases": ["T -> 0 recovers -pi^2/(720 a^3)"],
                "falsifiable_prediction": "Thermal crossover at k_B T ~ hbar c / (2 pi a).",
                "sympy_code": "import sympy as sp\nassert sp.zeta(-3) == sp.Rational(1, 120)",
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    node = await session._execute_single_mcts_rollout()

    assert node is not None
    assert len(referee_prompts) == 1
    r_prompt = referee_prompts[0]
    assert "Finite-Temperature Matsubara Casimir Branch" in r_prompt
    assert r"\mathcal{E}(a,T)" in r_prompt
    assert "Matsubara sum" in r_prompt
    assert "Thermal crossover at k_B T" in r_prompt
    assert "Compressed Blackboard:" in r_prompt

    child = next(p for p in session.proposals if p.proposal_id == "P-MCTS-1")
    assert child.average_score == 8.4
    assert "Verified zeta(-3) limit; needs finite-T check." in session.agents["referee"].last_speech


@pytest.mark.asyncio
@pytest.mark.integration
async def test_d2_live_mcts_batch_runs_peer_rubric_vote_before_converging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session(mcts_rollouts=2, budget_per_agent=20)
    _seed_verified_p1(session)
    session.phase = PhaseId.REFEREE_GATE_VOTE

    rollout_num = 0

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal rollout_num
        if "4-Axis Rubric Ballot" in user_prompt or "Score ONLY these non-self proposals" in user_prompt:
            ballots = []
            for pid in ("P1", "P-MCTS-1", "P-MCTS-2"):
                if f"'{pid}'" in user_prompt:
                    score = 9.8 if pid == "P-MCTS-2" else 6.5
                    ballots.append(
                        {
                            "target_proposal_id": pid,
                            "mathematical_consistency": score,
                            "limiting_case_recovery": score,
                            "empirical_compatibility": score,
                            "falsifiability": score,
                            "rationale": f"Peer score {score} for {pid}",
                        }
                    )
            return json.dumps({"ballots": ballots})
        if "Adversarial Referee" in system_prompt:
            sc = 9.5 if "P-MCTS-1" in user_prompt else 8.0
            return json.dumps({"score": sc, "rationale": f"Referee score {sc}"})
        rollout_num += 1
        return json.dumps(
            {
                "title": f"Casimir MCTS Branch {rollout_num}",
                "physical_regime": "3+1D QED",
                "assumptions": ["Parallel PEC plates"],
                "core_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                "steps": [{"step_number": 1, "statement": "Mode sum", "latex": r"\zeta(-3)=1/120"}],
                "limiting_cases": ["a -> inf"],
                "falsifiable_prediction": "F/A = -pi^2/(240 a^4)",
                "sympy_code": (
                    "import sympy as sp\n"
                    "a = sp.Symbol('a', positive=True)\n"
                    "E = -sp.pi**2 / (720 * a**3)\n"
                    "assert sp.zeta(-3) == sp.Rational(1, 120)\n"
                    "assert sp.simplify(sp.diff(E, a) - sp.pi**2 / (240 * a**4)) == 0\n"
                ),
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session._run_automated_mcts_search_batch()

    assert session.converged is False
    assert session.convergence_status == "UNCONFIRMED_CONSENSUS"
    assert session._search_batch_completed is True
    assert session.mcts_rollouts_completed == 2
    assert any(v.target_proposal_id == "P-MCTS-1" for v in session.votes)
    assert any(v.target_proposal_id == "P-MCTS-2" for v in session.votes)
    tallies = [e for e in session.events if e.event_type == "vote_tallied"]
    assert tallies and tallies[-1].payload["winning_proposal_id"] == "P-MCTS-2"
    assert session.winning_proposal_id == "P-MCTS-2"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_d3_gen2_scholar_bridge_context_feeds_theorist_synthesis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session(search_mode="standard")
    _seed_verified_p1(session)
    session.generation = 2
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
            objection="Clarify UV cutoff independence in zeta continuation.",
            resolved=False,
        )
    ]

    scholar_prompts: list[str] = []
    theorist_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Maya Lin" in system_prompt:
            scholar_prompts.append(user_prompt)
            return json.dumps(
                {
                    "bridge_idea": "Use zeta-heat-kernel Mellin bridge",
                    "suggested_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                }
            )
        theorist_prompts.append(user_prompt)
        return json.dumps(
            {
                "title": "Mellin-Unified Casimir Derivation",
                "physical_regime": "3+1D QED",
                "assumptions": ["Heat-kernel regulator"],
                "core_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                "steps": [{"step_number": 1, "statement": "Mellin transform", "latex": r"\zeta(-3)=1/120"}],
                "limiting_cases": ["a -> inf"],
                "falsifiable_prediction": "F/A = -pi^2/(240 a^4)",
                "sympy_code": "import sympy as sp\nassert sp.zeta(-3) == sp.Rational(1, 120)",
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session._run_next_generation_evolution()

    assert len(scholar_prompts) == 1
    assert "Compressed Blackboard:" in scholar_prompts[0]
    assert "Clarify UV cutoff independence" in scholar_prompts[0]
    assert session.agents["scholar_1"].last_speech == "Use zeta-heat-kernel Mellin bridge"

    assert len(theorist_prompts) == 1
    assert "Use zeta-heat-kernel Mellin bridge" in theorist_prompts[0]
    assert r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}" in theorist_prompts[0]
    assert any(p.proposal_id == "P1-G2" and p.title == "Mellin-Unified Casimir Derivation" for p in session.proposals)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_d4_custom_live_mcts_and_fork_abort_on_failure_and_use_parent_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session()
    _seed_verified_p1(session)
    session.phase = PhaseId.REFEREE_GATE_VOTE

    async def _fail_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fail_dispatch)

    # 1. Failed custom live MCTS rollout aborts cleanly without cloning canned QCD templates.
    rollout_node = await session._execute_single_mcts_rollout()
    assert rollout_node is None
    assert len(session.proposals) == 1

    # 2. Failed custom live manual fork raises RuntimeError without adding a cloned node.
    with pytest.raises(RuntimeError, match="Checkpoint fork aborted"):
        await session.fork_from_checkpoint("N-P1", branch_directive="Test finite conductivity")
    assert "N-FORK-1" not in session.mcts.nodes

    # 3. Partial JSON on custom live manual fork falls back to parent N-P1 Casimir snapshot (no QCD/BH bleed).
    async def _partial_fork_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(
            {
                "title": "Finite-Conductivity Casimir Fork",
                # Intentionally omit physical_regime, steps, limiting_cases, sympy_code to exercise fallback_tpl.
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _partial_fork_dispatch)
    fork_node = await session.fork_from_checkpoint(
        "N-P1", branch_directive="Finite plasma frequency"
    )
    assert fork_node.node_id == "N-FORK-1"
    fork_prop = next(p for p in session.proposals if p.proposal_id == "P-FORK-1")
    assert fork_prop.physical_regime == "3+1D QED between PEC parallel plates"
    # P1-33: Live forks must never inherit parent sympy_code when the LLM omits it.
    assert fork_prop.verification.code == ""
    assert fork_prop.verification.status == "FAILED"

    serialized = json.dumps(fork_prop.model_dump())
    for forbidden in ("k-string", "Douglas-Shenker", "Casimir-Sine", "Page curve", "Bekenstein"):
        assert forbidden not in serialized
