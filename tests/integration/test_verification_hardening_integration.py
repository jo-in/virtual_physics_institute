"""Integration tests for Phase 2 adversarial referee verification and mechanical VERIFIED hardening."""

from __future__ import annotations

import json

import pytest

from backend.orchestrator import DeliberationSession
from backend.schemas import DerivationStep, LLMConfig, PhaseId, Proposal, VerificationArtifact

WRONG_SELF_CONSISTENT_CASIMIR = (
    "import sympy as sp\n"
    "a = sp.Symbol('a', positive=True)\n"
    "E = -sp.pi**2 / (360 * a**3)\n"
    "assert sp.simplify(sp.diff(E, a) - sp.pi**2 / (120 * a**4)) == 0\n"
)

TRUE_CASIMIR = (
    "import sympy as sp\n"
    "a = sp.Symbol('a', positive=True)\n"
    "E = -sp.pi**2 / (720 * a**3)\n"
    "assert sp.simplify(-sp.diff(E, a) + sp.pi**2 / (240 * a**4)) == 0\n"
)


def _make_session() -> DeliberationSession:
    return DeliberationSession(
        problem="Derive the 3+1D Casimir energy per unit area E(a) in natural units.",
        scenario_key="custom_casimir_hardening",
        budget_per_agent=12,
        max_generations=1,
        search_mode="standard",
        max_repair_retries=0,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-hardening"),
        pace_seconds=0.0,
    )


def _make_proposal(pid: str, sympy_code: str, ansatz: str = r"\mathcal{E}(a) = -\frac{\pi^2}{360 a^3}") -> Proposal:
    return Proposal(
        proposal_id=pid,
        title=f"Casimir Ansatz {pid}",
        author_id="theorist",
        author_name="Dr. Emmy Noether",
        physical_regime="3+1D PEC parallel plates",
        assumptions=["Natural units hbar = c = 1"],
        core_ansatz_latex=ansatz,
        steps=[DerivationStep(step_number=1, statement="Mode sum", latex=ansatz)],
        limiting_cases=["a -> oo: E -> 0"],
        falsifiable_prediction="Attractive force",
        verification=VerificationArtifact(code=sympy_code, status="PENDING"),
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_adversarial_falsification_downgrades_verified_to_failed_and_prunes_in_phase4(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _make_session()
    session.phase = PhaseId.GROUNDING_BRAINSTORM
    p1 = _make_proposal("P1", WRONG_SELF_CONSISTENT_CASIMIR)
    session.proposals = [p1]
    session.mcts.ensure_root(session.problem, session._blackboard_dict())
    session.mcts.add_child_checkpoint(
        node_id="N-P1",
        parent_node_id="root",
        branch_label="P1",
        proposal=p1,
        author_id=p1.author_id,
        author_name=p1.author_name,
        blackboard_snapshot=session._blackboard_dict(),
    )

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if user_prompt.startswith("Verification Digest:"):
            # Pauli inspects P1's ansatz/code and writes an independent prefactor check that FAILS!
            assert "core_ansatz_latex" in user_prompt
            assert "sympy_code" in user_prompt
            return json.dumps(
                {
                    "fatal_flags": [],
                    "summary": "Running independent Casimir zeta(-3) prefactor test on P1.",
                    "adversarial_checks": [
                        {
                            "target_proposal_id": "P1",
                            "rationale": "Check P1 prefactor against zeta(-3)=1/120 -> -pi^2/(720 a^3).",
                            "sympy_code": (
                                "import sympy as sp\n"
                                "a = sp.Symbol('a', positive=True)\n"
                                "claimed = -sp.pi**2 / (360 * a**3)\n"
                                "expected = -sp.pi**2 * sp.zeta(-3) / (6 * a**3)\n"
                                "assert sp.simplify(claimed - expected) == 0, 'Factor-of-2 prefactor error'\n"
                            ),
                        }
                    ],
                }
            )
        return json.dumps({"ballots": []})

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)

    # Phase 2: P1 passes its own self-consistent SymPy script, then Pauli's adversarial check falsifies it!
    await session.advance_one_phase()
    assert p1.verification.status == "FAILED"
    assert p1.verification.trust_level == "UNVERIFIED"
    assert p1.verification.adversarial_check is not None
    assert p1.verification.adversarial_check.status == "FAILED"
    assert any("REFEREE ADVERSARIAL FALSIFICATION" in f for f in session.audit_flags)
    assert session.mcts.nodes["N-P1"].verification_status == "FAILED"

    adv_events = [e for e in session.events if e.event_type == "adversarial_verification_completed"]
    assert len(adv_events) == 1
    assert adv_events[0].payload["outcome"] == "FALSIFIED"

    # Phase 4: Falsified proposal is penalized and pruned, cannot win.
    session.phase = PhaseId.ADVERSARIAL_DEBATE
    await session.advance_one_phase()
    assert p1.pruned is True
    assert p1.referee_gate_penalty == 3.5
    assert session.winning_proposal_id is None


@pytest.mark.asyncio
@pytest.mark.integration
async def test_adversarial_corroboration_upgrades_trust_and_script_error_does_not_blame_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _make_session()
    session.phase = PhaseId.GROUNDING_BRAINSTORM
    p1 = _make_proposal("P1", TRUE_CASIMIR, ansatz=r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}")
    p2 = _make_proposal("P2", TRUE_CASIMIR, ansatz=r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}")
    session.proposals = [p1, p2]

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(
            {
                "fatal_flags": [],
                "summary": "Testing P1 and P2 independently.",
                "adversarial_checks": [
                    {
                        "target_proposal_id": "P1",
                        "rationale": "Independent zeta(-3) check on P1.",
                        "sympy_code": (
                            "import sympy as sp\n"
                            "a = sp.Symbol('a', positive=True)\n"
                            "E = -sp.pi**2 / (720 * a**3)\n"
                            "assert sp.simplify(E + sp.pi**2 * sp.zeta(-3) / (6 * a**3)) == 0\n"
                        ),
                    },
                    {
                        "target_proposal_id": "P2",
                        "rationale": "Buggy referee script with NameError.",
                        "sympy_code": (
                            "import sympy as sp\n"
                            "assert undefined_referee_var == 0\n"
                        ),
                    },
                ],
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    # P1 corroborated -> ADVERSARIALLY_VERIFIED
    assert p1.verification.status == "VERIFIED"
    assert p1.verification.trust_level == "ADVERSARIALLY_VERIFIED"
    assert p1.verification.adversarial_check is not None
    assert p1.verification.adversarial_check.status == "VERIFIED"

    # P2 referee script had NameError -> proposal remains VERIFIED, adversarial_check marked WARNING
    assert p2.verification.status == "VERIFIED"
    assert p2.verification.trust_level == "SELF_VERIFIED"
    assert p2.verification.adversarial_check is not None
    assert p2.verification.adversarial_check.status == "WARNING"

    adv_events = [e for e in session.events if e.event_type == "adversarial_verification_completed"]
    outcomes = {e.payload["proposal_id"]: e.payload["outcome"] for e in adv_events}
    assert outcomes == {"P1": "CORROBORATED", "P2": "SCRIPT_ERROR"}


@pytest.mark.asyncio
@pytest.mark.integration
async def test_suspicious_proposal_downgraded_to_warning_and_preserved_in_phase4_and_phase5(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _make_session()
    session.phase = PhaseId.GROUNDING_BRAINSTORM
    p1 = _make_proposal("P1", TRUE_CASIMIR, ansatz=r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}")
    session.proposals = [p1]

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if user_prompt.startswith("Verification Digest:"):
            return json.dumps(
                {
                    "fatal_flags": [],
                    "summary": "P1 check is incomplete; downgrading to WARNING.",
                    "suspicious_proposal_ids": ["P1"],
                }
            )
        if "Score ONLY these non-self proposals:" in user_prompt:
            return json.dumps(
                {
                    "ballots": [
                        {
                            "target_proposal_id": "P1",
                            "mathematical_consistency": 8.0,
                            "limiting_case_recovery": 8.0,
                            "empirical_compatibility": 8.0,
                            "falsifiability": 8.0,
                            "rationale": "Needs stronger checks.",
                        }
                    ]
                }
            )
        if "Final Verification Digest:" in user_prompt:
            return json.dumps({"verified": False, "summary": "Published with WARNING caveat."})
        if "Return JSON: {ste100_markdown}" in user_prompt:
            return json.dumps({"ste100_markdown": "Plain report."})
        if "Return JSON: {title, technical_paper_markdown}" in user_prompt:
            return json.dumps({"title": "Casimir Study", "technical_paper_markdown": "Paper."})
        return json.dumps({"approved": True, "caveats": []})

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)

    # Phase 2 downgrades P1 to WARNING / SELF_VERIFIED_WEAK
    await session.advance_one_phase()
    assert p1.verification.status == "WARNING"
    assert p1.verification.trust_level == "SELF_VERIFIED_WEAK"
    assert any("Adversarial Referee" in w for w in p1.verification.verification_warnings)

    # Phase 4 applies 1.0 penalty (8.0 - 1.0 = 7.0)
    session.phase = PhaseId.ADVERSARIAL_DEBATE
    await session.advance_one_phase()
    assert p1.referee_gate_penalty == 1.0
    assert p1.average_score == 7.0

    # Phase 5 preserves WARNING & SELF_VERIFIED_WEAK on final_verification
    await session.advance_one_phase()
    assert session.report is not None
    assert session.report.final_verification.status == "WARNING"
    assert session.report.final_verification.trust_level == "SELF_VERIFIED_WEAK"
    assert "Verification Warnings:" in session.report.to_combined_markdown()
