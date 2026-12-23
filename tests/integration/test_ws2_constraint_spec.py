"""Integration tests for WS-2: Phase 0 Frozen Physics Constraint Spec & mechanical gating."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.mcts import compute_proposal_reward
from backend.orchestrator import DeliberationSession
from backend.orchestrator.constraint_spec import ConstraintCheckSpec, PhysicsConstraintSpec
from backend.orchestrator.search_runners import _proposal_search_rank
from backend.persistence import PersistenceStore
from backend.schemas import ArxivPaper, DerivationStep, LLMConfig, PhaseId, Proposal, VerificationArtifact


async def _no_arxiv(_problem: str, _max_results: int) -> list[ArxivPaper]:
    return []


CASIMIR_SPEC = PhysicsConstraintSpec(
    title="3+1D Casimir Plate Energy Spec",
    conventions={"units": "natural (hbar=c=1)", "sign": "attractive energy < 0"},
    target_quantity="Casimir vacuum energy per unit area E(a)",
    expected_symbols=["a"],
    symbol_assumptions={"a": "positive=True"},
    checks=[
        ConstraintCheckSpec(
            name="large_separation_limit",
            category="limit",
            description="E(a) -> 0 as a -> oo",
            sympy_code="assert _osp.limit(RESULT_EXPR, a, _osp.oo) == 0\n",
            required=True,
        ),
        ConstraintCheckSpec(
            name="exact_prefactor",
            category="empirical_bound",
            description="E(a) equals -pi^2 / (720 a^3)",
            sympy_code="assert _osp.simplify(RESULT_EXPR + _osp.pi**2 / (720 * a**3)) == 0\n",
            required=True,
        ),
    ],
    frozen=True,
    authored_by="Seminar Chair",
)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_frozen_constraint_spec_rejects_self_verified_wrong_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Derive the 3+1D Casimir energy per unit area E(a) in natural units.",
        scenario_key="custom_ws2_spec",
        budget_per_agent=10,
        max_generations=1,
        search_mode="standard",
        max_repair_retries=0,
        max_scratchpad_turns=0,
        constraint_spec=CASIMIR_SPEC,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-ws2-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_no_arxiv,
    )

    session.phase = PhaseId.GROUNDING_BRAINSTORM
    # P1 passes its OWN self-consistent SymPy script (-pi^2/(360 a^3)), but violates CASIMIR_SPEC!
    p1 = Proposal(
        proposal_id="P1",
        title="Wrong Prefactor Casimir",
        author_id="theorist",
        author_name="Dr. Emmy Noether",
        physical_regime="3+1D PEC plates",
        assumptions=["Natural units"],
        core_ansatz_latex=r"\mathcal{E}(a) = -\frac{\pi^2}{360 a^3}",
        steps=[DerivationStep(step_number=1, statement="Mode sum", latex="E(a)")],
        limiting_cases=["a -> oo: E -> 0"],
        falsifiable_prediction="Force",
        verification=VerificationArtifact(
            code=(
                "import sympy as sp\n"
                "a = sp.Symbol('a', positive=True)\n"
                "RESULT_EXPR = -sp.pi**2 / (360 * a**3)\n"
                "assert sp.simplify(sp.diff(RESULT_EXPR, a) - sp.pi**2 / (120 * a**4)) == 0\n"
            ),
            status="PENDING",
        ),
    )
    # P2 passes BOTH its own script AND the frozen CASIMIR_SPEC!
    p2 = Proposal(
        proposal_id="P2",
        title="Exact Casimir Energy",
        author_id="computational",
        author_name="Dr. Lev Landau",
        physical_regime="3+1D PEC plates",
        assumptions=["Natural units"],
        core_ansatz_latex=r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
        steps=[DerivationStep(step_number=1, statement="Zeta regularization", latex="E(a)")],
        limiting_cases=["a -> oo: E -> 0"],
        falsifiable_prediction="Force",
        verification=VerificationArtifact(
            code=(
                "import sympy as sp\n"
                "a = sp.Symbol('a')\n"
                "RESULT_EXPR = -sp.pi**2 / (720 * a**3)\n"
                "assert sp.simplify(-sp.diff(RESULT_EXPR, a) + sp.pi**2 / (240 * a**4)) == 0\n"
            ),
            status="PENDING",
        ),
    )
    session.proposals = [p1, p2]

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if user_prompt.startswith("Verification Digest:"):
            return json.dumps({"fatal_flags": [], "summary": "Audited P1 and P2."})
        return json.dumps(
            {
                "ballots": [
                    {
                        "target_proposal_id": "P1",
                        "mathematical_consistency": 9.5,
                        "limiting_case_recovery": 9.5,
                        "empirical_compatibility": 9.5,
                        "falsifiability": 9.5,
                        "rationale": "Eloquent wrong answer",
                    },
                    {
                        "target_proposal_id": "P2",
                        "mathematical_consistency": 8.0,
                        "limiting_case_recovery": 8.0,
                        "empirical_compatibility": 8.0,
                        "falsifiability": 8.0,
                        "rationale": "Exact answer",
                    },
                ]
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)

    # Phase 2: P1 passes self-check, then is mechanically downgraded to FAILED by frozen spec!
    await session.advance_one_phase()
    assert p1.verification.status == "FAILED"
    assert p1.verification.spec_checks_total == 2
    assert p1.verification.spec_checks_passed == 1
    assert p1.verification.spec_pass_rate == 0.5
    assert any("FROZEN CONSTRAINT SPEC FAILED" in f for f in session.audit_flags)

    assert p2.verification.status == "VERIFIED"
    assert p2.verification.spec_checks_total == 2
    assert p2.verification.spec_checks_passed == 2
    assert p2.verification.spec_pass_rate == 1.0

    # Spec-passing P2 strictly outranks P1 in both MCTS reward and Beam/Halving ranking
    assert compute_proposal_reward(p2) > compute_proposal_reward(p1)
    assert _proposal_search_rank(p2) > _proposal_search_rank(p1)

    # Phase 4: P1 is pruned despite higher rubric rhetoric; P2 wins!
    session.phase = PhaseId.ADVERSARIAL_DEBATE
    await session.advance_one_phase()
    assert p1.pruned is True
    assert p2.pruned is False
    assert session.winning_proposal_id == "P2"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase0_spec_drafting_freezes_spec_and_injects_contract_into_phase1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Derive the 3+1D Casimir vacuum energy E(a) in natural units.",
        scenario_key="custom_ws2_phase0",
        budget_per_agent=10,
        max_generations=1,
        search_mode="standard",
        max_scratchpad_turns=0,
        enable_phase0_spec=True,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-ws2-test"),
        pace_seconds=0.0,
        arxiv_fetcher=_no_arxiv,
    )

    phase1_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Formalize an independent, executable Physics Constraint Spec" in system_prompt:
            return json.dumps(
                {
                    "title": "Casimir Frozen Spec",
                    "conventions": {"units": "hbar = c = 1"},
                    "target_quantity": "E(a)",
                    "expected_symbols": ["a"],
                    "symbol_assumptions": {"a": "positive=True"},
                    "checks": [
                        {
                            "name": "vanishes_at_infinity",
                            "category": "limit",
                            "description": "E(a) -> 0 as a -> oo",
                            "sympy_code": "assert _osp.limit(RESULT_EXPR, a, _osp.oo) == 0\n",
                            "required": True,
                        }
                    ],
                }
            )
        phase1_prompts.append(user_prompt)
        return json.dumps(
            {
                "title": "Casimir Derivation",
                "physical_regime": "3+1D QFT",
                "assumptions": ["hbar=c=1"],
                "core_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                "steps": [{"step_number": 1, "statement": "Regularize", "latex": "E(a)"}],
                "limiting_cases": ["a -> oo: 0"],
                "falsifiable_prediction": "Force",
                "sympy_code": (
                    "import sympy as sp\n"
                    "a = sp.Symbol('a', positive=True)\n"
                    "RESULT_EXPR = -sp.pi**2 / (720 * a**3)\n"
                    "assert sp.limit(RESULT_EXPR, a, sp.oo) == 0\n"
                ),
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)

    # First advance executes Phase 0 (SPEC_FORMALIZATION) and pauses before Phase 1 brainstorm.
    await session.advance_one_phase()
    assert session.phase == PhaseId.SPEC_FORMALIZATION
    assert session.constraint_spec is not None
    assert session.constraint_spec.frozen is True
    assert len(session.constraint_spec.checks) == 1
    assert any(e.event_type == "constraint_spec_frozen" for e in session.events)
    assert phase1_prompts == []

    # Second advance executes Phase 1 (GROUNDING_BRAINSTORM) with the frozen contract injected.
    await session.advance_one_phase()
    assert session.phase == PhaseId.GROUNDING_BRAINSTORM
    assert phase1_prompts
    assert all("RESULT_EXPR" in p and "vanishes_at_infinity" in p for p in phase1_prompts)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase0_restore_from_store_and_conditional_skip_when_disabled(
    tmp_path: Path,
) -> None:
    store = PersistenceStore(database_url=f"sqlite:///{tmp_path / 'phase0_state.db'}")
    try:
        # 1. With pre-built constraint_spec, IDLE -> SPEC_FORMALIZATION -> restore -> GROUNDING_BRAINSTORM
        s_with_p0 = DeliberationSession(
            problem="Derive the 3+1D Casimir energy E(a).",
            scenario_key="qcd_k_string",
            budget_per_agent=8,
            max_generations=1,
            search_mode="standard",
            max_scratchpad_turns=0,
            enable_phase0_spec=True,
            constraint_spec=CASIMIR_SPEC,
            llm_config=LLMConfig(provider="benchmark"),
            pace_seconds=0.0,
            store=store,
            arxiv_fetcher=_no_arxiv,
        )
        await s_with_p0.advance_one_phase()
        assert s_with_p0.phase == PhaseId.SPEC_FORMALIZATION
        assert s_with_p0.constraint_spec is not None
        assert s_with_p0.proposals == []

        restored = DeliberationSession.restore_from_store(
            s_with_p0.session_id, store, pace_seconds=0.0
        )
        assert restored is not None
        assert restored.phase == PhaseId.SPEC_FORMALIZATION
        assert restored.constraint_spec is not None
        restored._arxiv_fetcher = _no_arxiv

        await restored.advance_one_phase()
        assert restored.phase == PhaseId.GROUNDING_BRAINSTORM
        assert len(restored.proposals) >= 1

        # 2. With enable_phase0_spec=False and no spec, IDLE skips directly to GROUNDING_BRAINSTORM
        s_skip_p0 = DeliberationSession(
            problem="Derive the 3+1D Casimir energy E(a).",
            scenario_key="qcd_k_string",
            budget_per_agent=8,
            max_generations=1,
            search_mode="standard",
            max_scratchpad_turns=0,
            enable_phase0_spec=False,
            llm_config=LLMConfig(provider="benchmark"),
            pace_seconds=0.0,
            store=store,
            arxiv_fetcher=_no_arxiv,
        )
        await s_skip_p0.advance_one_phase()
        assert s_skip_p0.phase == PhaseId.GROUNDING_BRAINSTORM
        assert len(s_skip_p0.proposals) >= 1
    finally:
        store.close()
