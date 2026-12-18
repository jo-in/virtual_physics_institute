"""Integration tests for Group B (Phase 1 live arXiv grounding and Phase 2 generalized repair & audit)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.orchestrator import DeliberationSession
from backend.schemas import (
    ArxivPaper,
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
        "budget_per_agent": 15,
        "max_generations": 1,
        "search_mode": "standard",
        "llm_config": LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test-key"),
        "pace_seconds": 0.0,
    }
    params.update(kwargs)
    return DeliberationSession(**params)


def _casimir_proposal_json(title: str, sympy_code: str) -> str:
    return json.dumps(
        {
            "title": title,
            "physical_regime": "3+1D free electromagnetic field between perfectly conducting plates",
            "assumptions": ["Parallel plates at separation a", "Zeta-function / cutoff regularization"],
            "core_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2 \hbar c}{720 a^3}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Sum transverse photon modes with Dirichlet boundary conditions.",
                    "latex": r"k_z = \frac{n \pi}{a}, \quad n \in \mathbb{N}",
                }
            ],
            "limiting_cases": ["a -> infinity recovers zero vacuum shift"],
            "falsifiable_prediction": "Force per unit area F/A = -pi^2 hbar c / (240 a^4).",
            "sympy_code": sympy_code,
        }
    )


def _make_failed_proposal(proposal_id: str = "P1", author_id: str = "theorist") -> Proposal:
    return Proposal(
        proposal_id=proposal_id,
        title="Broken Casimir Normalization",
        author_id=author_id,
        author_name="Dr. Emmy Noether" if author_id == "theorist" else "Dr. Lev Landau",
        generation=1,
        physical_regime="3+1D QED",
        assumptions=["Parallel plates"],
        core_ansatz_latex=r"\mathcal{E} = -1/a^3",
        steps=[DerivationStep(step_number=1, statement="Mode sum", latex=r"\zeta(-3)=1/120")],
        limiting_cases=["a -> inf"],
        falsifiable_prediction="F/A ~ a^-4",
        verification=VerificationArtifact(
            code="import sympy as sp\nassert 1 == 2, 'broken prefactor'",
            status="PENDING",
        ),
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase1_passes_live_arxiv_constraint_text_and_neutral_speech(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session()
    papers = [
        ArxivPaper(
            arxiv_id="2401.99999",
            title="Parallel Plate Casimir Modes",
            authors=["A. Physicist"],
            published="2024-01-15",
            primary_category="hep-th",
            summary="Casimir force scales as -pi^2/(240 a^4) after zeta regularization.",
            key_constraint="",
            url="https://arxiv.org/abs/2401.99999",
        )
    ]

    async def _fake_arxiv(problem: str, max_results: int = 4) -> list[ArxivPaper]:
        return papers

    monkeypatch.setattr("backend.orchestrator.fetch_arxiv_papers", _fake_arxiv)

    seen_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        seen_prompts.append(user_prompt)
        if "Dr. Lev Landau" in system_prompt:
            raise RuntimeError("simulated single-agent failure")
        return _casimir_proposal_json(
            title="Zeta-Regularized Casimir Plate Energy",
            sympy_code="import sympy as sp\nassert sp.zeta(-3) == sp.Rational(1, 120)",
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    assert session.phase == PhaseId.GROUNDING_BRAINSTORM
    assert seen_prompts
    assert all("2401.99999: Casimir force scales as -pi^2/(240 a^4)" in p for p in seen_prompts)

    # Pre-call speech must be neutral; failed custom slot (computational) must be skipped, not faked.
    pre_moves = [
        e
        for e in session.events
        if e.event_type == "agent_moved" and e.payload.get("status_text") == "Formulating isolated ansatz"
    ]
    assert pre_moves
    assert all("Custom Proposal" not in str(e.payload.get("speech", "")) for e in pre_moves)
    assert all("k-string" not in str(e.payload.get("speech", "")) for e in pre_moves)

    author_ids = {p.author_id for p in session.proposals}
    assert "computational" not in author_ids
    assert len(session.proposals) == 3
    assert session.agents["theorist"].last_speech.endswith("Zeta-Regularized Casimir Plate Energy")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase1_custom_live_raises_when_all_proposers_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session()

    async def _fake_arxiv(problem: str, max_results: int = 4) -> list[ArxivPaper]:
        return []

    async def _boom(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        raise RuntimeError("all providers unavailable")

    monkeypatch.setattr("backend.orchestrator.fetch_arxiv_papers", _fake_arxiv)
    monkeypatch.setattr(session.llm, "_dispatch_provider", _boom)

    with pytest.raises(RuntimeError, match="no live agent produced a valid proposal"):
        await session.advance_one_phase()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase2_live_repairs_failed_p1_across_multiple_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session(max_repair_retries=2)
    session.phase = PhaseId.GROUNDING_BRAINSTORM
    session.proposals = [_make_failed_proposal("P1", "theorist")]

    repair_calls = 0

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        nonlocal repair_calls
        if "Adversarial Referee" in system_prompt:
            return json.dumps({"fatal_flags": [], "summary": "All checks verified after retry 2."})
        repair_calls += 1
        if repair_calls == 1:
            return json.dumps(
                {
                    "explanation": "First pass fixed zeta sign but left wrong integer",
                    "new_ansatz_latex": r"\mathcal{E}(a) = -\pi^2/(360 a^3)",
                    "patched_sympy_code": "import sympy as sp\nassert 2 == 3, 'still wrong'",
                }
            )
        return json.dumps(
            {
                "explanation": "Corrected 720 denominator from zeta(-3)=1/120",
                "new_ansatz_latex": r"\mathcal{E}(a) = -\pi^2/(720 a^3)",
                "patched_sympy_code": "import sympy as sp\nassert sp.zeta(-3) == sp.Rational(1, 120)",
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    p1 = session.proposals[0]
    assert p1.verification.status == "VERIFIED"
    assert p1.verification.repair_attempts == 2
    assert p1.verification.patched_by == "Leo Alvarez"

    patches = [e for e in session.events if e.event_type == "scholar_patch_applied"]
    assert len(patches) == 2
    assert patches[0].payload["attempt"] == 1
    assert patches[1].payload["attempt"] == 2

    repair_moves = [
        e
        for e in session.events
        if e.event_type == "agent_moved" and "Repairing P1" in str(e.payload.get("status_text", ""))
    ]
    assert len(repair_moves) == 2
    assert all("Diagnosing verification failure on P1" in e.payload["speech"] for e in repair_moves)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase2_live_falls_back_to_author_when_scholar2_budget_exhausted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session(budget_per_agent=5, max_repair_retries=1)
    session.phase = PhaseId.GROUNDING_BRAINSTORM
    session.proposals = [_make_failed_proposal("P1", "theorist")]

    # Exhaust scholar_2 exploratory budget (leaving only closing_reserve=1).
    for i in range(4):
        session.budget.consume("scholar_2", "grounding_and_brainstorm", 1, f"burn-{i}")

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        if "Adversarial Referee" in system_prompt:
            return json.dumps({"fatal_flags": [], "summary": "Author self-repair succeeded."})
        return json.dumps(
            {
                "explanation": "Author corrected prefactor",
                "new_ansatz_latex": r"\mathcal{E}(a) = -\pi^2/(720 a^3)",
                "patched_sympy_code": "import sympy as sp\nassert 2 + 2 == 4",
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    p1 = session.proposals[0]
    assert p1.verification.status == "VERIFIED"
    assert p1.verification.patched_by == "Dr. Emmy Noether"
    assert session.budget.used("scholar_2") == 4


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase2_referee_audit_receives_logs_and_updates_blackboard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _live_custom_session(max_repair_retries=0)
    session.phase = PhaseId.GROUNDING_BRAINSTORM
    session.proposals = [_make_failed_proposal("P1", "theorist")]

    audit_prompts: list[str] = []

    async def _fake_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        audit_prompts.append(user_prompt)
        return json.dumps(
            {
                "fatal_flags": ["P1 failed SymPy prefactor assertion"],
                "summary": "Audited P1: SymPy prefactor assertion failed.",
            }
        )

    monkeypatch.setattr(session.llm, "_dispatch_provider", _fake_dispatch)
    await session.advance_one_phase()

    assert len(audit_prompts) == 1
    assert "P1" in audit_prompts[0]
    assert "FAILED" in audit_prompts[0]
    assert "broken prefactor" in audit_prompts[0]

    assert session.audit_flags == ["P1 failed SymPy prefactor assertion"]
    assert session.agents["referee"].last_speech == "Audited P1: SymPy prefactor assertion failed."
    assert session._blackboard_dict()["referee_audit_flags"] == ["P1 failed SymPy prefactor assertion"]

    audit_events = [e for e in session.events if e.event_type == "verification_audited"]
    assert len(audit_events) == 1
    assert audit_events[0].payload["fatal_flags"] == ["P1 failed SymPy prefactor assertion"]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_phase1_failure_raises_phase_execution_error_and_rolls_back_phase(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.orchestrator import PhaseExecutionError

    session = _live_custom_session()
    assert session.phase == PhaseId.IDLE
    initial_gen = session.generation

    async def _failing_dispatch(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        raise RuntimeError("simulated upstream timeout")

    monkeypatch.setattr(session.llm, "_dispatch_provider", _failing_dispatch)
    with pytest.raises(PhaseExecutionError, match="no live agent produced a valid proposal"):
        await session.advance_one_phase()

    assert session.phase == PhaseId.IDLE
    assert session.generation == initial_gen
