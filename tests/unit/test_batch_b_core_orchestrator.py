"""Targeted unit regression tests for Batch B core orchestrator & runtime fixes (#35, #39, #40, #60, #61, #62)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from agentic_science_core import app as app_mod
from agentic_science_core.budget import BudgetRecord
from agentic_science_core.evals.runner import extract_vpi_submission
from agentic_science_core.llm_provider import LLMCallResult
from agentic_science_core.orchestrator import DeliberationSession
from agentic_science_core.orchestrator.mcts_runner import _score_verified_branch
from agentic_science_core.orchestrator.session import PhaseExecutionError
from agentic_science_core.persistence import PersistenceStore
from agentic_science_core.pubsub import InMemoryPubSub
from agentic_science_core.schemas import (
    ArxivPaper,
    DerivationStep,
    DualFormatReport,
    LLMConfig,
    MCTSNodeCheckpoint,
    PhaseId,
    Proposal,
    VerificationArtifact,
)
from vibe_bio.plugin import VibeDomainPlugin
from vpi_physics.plugin import PhysicsDomainPlugin


def _make_prop(
    pid: str,
    *,
    author_id: str = "theorist",
    generation: int = 1,
    status: str = "VERIFIED",
    trust_level: str = "SELF_VERIFIED",
    average_score: float = 0.0,
    code: str = "import sympy as sp\nassert sp.Integer(1) == 1\n",
) -> Proposal:
    return Proposal(
        proposal_id=pid,
        title=f"Proposal {pid}",
        author_id=author_id,
        author_name=f"Author {author_id}",
        generation=generation,
        physical_regime="Test",
        assumptions=["A1"],
        core_ansatz_latex="x = 1",
        steps=[DerivationStep(step_number=1, statement="S1", latex="x = 1")],
        limiting_cases=["x -> 1"],
        falsifiable_prediction="P",
        average_score=average_score,
        verification=VerificationArtifact(
            code=code,
            status=status,  # type: ignore[arg-type]
            trust_level=trust_level,  # type: ignore[arg-type]
        ),
    )


def _dummy_budget_record(agent_id: str = "referee") -> BudgetRecord:
    return BudgetRecord(
        agent_id=agent_id,
        call_number=1,
        max_calls=12,
        remaining_calls=11,
        generation=1,
        phase="referee_gate_vote",
        purpose="test",
        provider="openai",
        model="gpt-4o",
    )


# ---------------------------------------------------------------------------
# Issue #35: Post-MCTS Phase 4 failure rollback must not enter standard evolution
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize("mode", ["mcts", "beam_search", "sequential_halving"])
def test_issue35_should_continue_to_next_generation_only_allows_standard_mode(mode: str) -> None:
    session = DeliberationSession(
        problem="Test search mode guard",
        scenario_key="custom",
        budget_per_agent=12,
        max_generations=3,
        search_mode=mode,  # type: ignore[arg-type]
        llm_config=LLMConfig(provider="benchmark"),
        pace_seconds=0.0,
        domain_plugin=PhysicsDomainPlugin(),
    )
    assert session._should_continue_to_next_generation() is False

    std_session = DeliberationSession(
        problem="Test standard mode",
        scenario_key="custom",
        budget_per_agent=12,
        max_generations=3,
        search_mode="standard",
        llm_config=LLMConfig(provider="benchmark"),
        pace_seconds=0.0,
        domain_plugin=PhysicsDomainPlugin(),
    )
    assert std_session._should_continue_to_next_generation() is True


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue35_post_mcts_phase4_failure_retry_reruns_phase4_then_phase5(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Test MCTS rollback retry",
        scenario_key="custom",
        budget_per_agent=12,
        max_generations=2,
        search_mode="mcts",
        mcts_rollouts=2,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        domain_plugin=PhysicsDomainPlugin(),
    )
    session.phase = PhaseId.REFEREE_GATE_VOTE
    session.generation = 1
    base_prop = _make_prop("P1", generation=1, average_score=7.5)
    session.proposals = [base_prop]
    session.winning_proposal_id = "P1"

    rollout_calls = 0

    async def _fake_rollout(s: DeliberationSession) -> MCTSNodeCheckpoint:
        nonlocal rollout_calls
        rollout_calls += 1
        s.mcts_rollouts_completed += 1
        pid = f"P-MCTS-{rollout_calls}"
        p = _make_prop(pid, generation=s.generation, average_score=8.8)
        s.proposals.append(p)
        return MCTSNodeCheckpoint(
            node_id=f"N-{pid}",
            session_id=s.session_id,
            branch_label=pid,
            proposal_id=pid,
            author_id="theorist",
            author_name="Theorist",
            generation=s.generation,
        )

    phase4_calls = 0

    async def _flaky_phase4() -> None:
        nonlocal phase4_calls
        phase4_calls += 1
        if phase4_calls == 1:
            raise PhaseExecutionError("Transient Phase 4 failure after rollouts")
        session.winning_proposal_id = "P-MCTS-2"

    next_gen_called = False

    async def _fail_if_next_gen() -> None:
        nonlocal next_gen_called
        next_gen_called = True
        raise AssertionError("MCTS retry must never enter linear _run_next_generation_evolution()")

    phase5_called = False

    async def _fake_phase5() -> None:
        nonlocal phase5_called
        phase5_called = True
        session.phase = PhaseId.COMPLETED

    monkeypatch.setattr(
        "agentic_science_core.orchestrator.mcts_runner.execute_single_mcts_rollout",
        _fake_rollout,
    )
    monkeypatch.setattr(session, "_run_phase4_referee_gate_and_vote", _flaky_phase4)
    monkeypatch.setattr(session, "_run_next_generation_evolution", _fail_if_next_gen)
    monkeypatch.setattr(session, "_run_phase5_synthesize_and_publish", _fake_phase5)

    # First attempt: runs both rollouts, then Phase 4 raises -> rolled back to gen=1, REFEREE_GATE_VOTE
    with pytest.raises(PhaseExecutionError):
        await session.advance_one_phase()

    assert rollout_calls == 2
    assert session.mcts_rollouts_completed == 2
    assert session.generation == 1
    assert session.phase == PhaseId.REFEREE_GATE_VOTE
    assert session._search_batch_completed is False

    # Retry: must NOT enter linear evolution, must NOT re-run rollouts, must re-run Phase 4 and restore gen=2
    phase_after_retry = await session.advance_one_phase()
    assert next_gen_called is False
    assert rollout_calls == 2
    assert phase4_calls == 2
    assert session.generation == 2
    assert session._search_batch_completed is True
    assert phase_after_retry == PhaseId.REFEREE_GATE_VOTE

    # Next advance: enters Phase 5 and completes cleanly
    final_phase = await session.advance_one_phase()
    assert phase5_called is True
    assert final_phase == PhaseId.COMPLETED


# ---------------------------------------------------------------------------
# Issue #39: _score_verified_branch must return default_score on live referee failure
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue39_score_verified_branch_uses_default_score_when_live_referee_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Test branch scoring fallback",
        scenario_key="custom",
        budget_per_agent=12,
        max_generations=1,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        domain_plugin=PhysicsDomainPlugin(),
    )

    async def _failing_referee(*_args: Any, **_kwargs: Any) -> LLMCallResult:
        return LLMCallResult(
            data={},
            record=_dummy_budget_record("referee"),
            fallback_reason="timeout",
        )

    monkeypatch.setattr(session.llm, "call_agent_json_ex", _failing_referee)

    # Fresh verified branch starts at average_score=0.0 -> must receive default_score (8.2), not 0.0
    fresh_prop = _make_prop("P-MCTS-1", average_score=0.0)
    score_fresh = await _score_verified_branch(
        session,
        fresh_prop,
        fresh_prop.verification,
        default_score=8.2,
        purpose="MCTS Scoring",
    )
    assert score_fresh == pytest.approx(8.2)

    # Already-scored branch keeps its existing positive score
    scored_prop = _make_prop("P-MCTS-2", average_score=7.6)
    score_existing = await _score_verified_branch(
        session,
        scored_prop,
        scored_prop.verification,
        default_score=8.2,
        purpose="MCTS Scoring",
    )
    assert score_existing == pytest.approx(7.6)


# ---------------------------------------------------------------------------
# Issue #40: skip_ste100=True caveat & extract_vpi_submission subject gating
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue40_skip_ste100_does_not_append_false_budget_caveat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = DeliberationSession(
        problem="Derive the harmonic oscillator ground state energy",
        scenario_key="custom_eval_case",
        budget_per_agent=8,
        max_generations=1,
        skip_ste100=True,
        llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
        pace_seconds=0.0,
        domain_plugin=PhysicsDomainPlugin(),
    )
    winner = _make_prop("P1", status="VERIFIED", trust_level="SPEC_VERIFIED", average_score=9.0)
    session.proposals = [winner]
    session.winning_proposal_id = "P1"

    async def _fake_verif(code: str, *_args: Any, **_kwargs: Any) -> VerificationArtifact:
        return VerificationArtifact(code=code, status="VERIFIED", trust_level="SPEC_VERIFIED")

    async def _fake_llm(*_args: Any, **kwargs: Any) -> LLMCallResult:
        purpose = str(kwargs.get("purpose") or "")
        if "Multi-Prover Sign-off" in purpose:
            data: dict[str, Any] = {"verified": True, "summary": "Verified."}
        elif "Technical Physics Paper" in purpose:
            data = {"title": "Harmonic Oscillator", "technical_paper_markdown": "## Derivation\n$E_0 = \\hbar\\omega/2$."}
        else:
            data = {"approved": True, "caveats": [], "mismatches": []}
        return LLMCallResult(data=data, record=_dummy_budget_record(str(kwargs.get("agent_id", "theorist"))))

    monkeypatch.setattr(session, "_run_verification", _fake_verif)
    monkeypatch.setattr(session, "apply_verification_strength", lambda art, _latex="": art)
    monkeypatch.setattr(session.llm, "call_agent_json_ex", _fake_llm)

    await session._run_phase5_synthesize_and_publish()

    assert session.report is not None
    assert "no drafter had remaining budget" not in session.report.final_verification_caveat
    assert session.report.final_verification_subject == "P1"


@pytest.mark.unit
def test_issue40_extract_vpi_submission_uses_final_verification_when_subject_matches_winner() -> None:
    session = DeliberationSession(
        problem="Test eval submission extraction",
        scenario_key="custom_eval_case",
        budget_per_agent=8,
        max_generations=1,
        llm_config=LLMConfig(provider="benchmark"),
        pace_seconds=0.0,
        domain_plugin=PhysicsDomainPlugin(),
    )
    winner = _make_prop("P1", status="VERIFIED", trust_level="SPEC_VERIFIED", average_score=9.1)
    session.proposals = [winner]
    session.winning_proposal_id = "P1"

    # Case 1: Phase 5 re-verification FAILED and caveat is non-empty, subject == winner -> MUST reflect FAILED
    session.report = DualFormatReport(
        title="Rejected Manuscript",
        winning_proposal_id="P1",
        contributors=["Theorist"],
        generations_completed=1,
        total_llm_calls_used=5,
        ste100_plain_english_markdown="Summary.",
        technical_paper_markdown="Paper.",
        final_verification=VerificationArtifact(
            code="import sympy as sp\nassert False\n",
            status="FAILED",
            trust_level="UNVERIFIED",
        ),
        final_verification_subject="P1",
        final_verification_caveat="Referee flagged a script-vs-prose mismatch.",
    )
    sub, internal_verified, wid, score, trust = extract_vpi_submission(session)
    assert wid == "P1"
    assert score == pytest.approx(9.1)
    assert internal_verified is False
    assert trust == "UNVERIFIED"
    assert "assert False" in sub.sympy_code

    # Case 2: Phase 5 fell back to scenario-reference -> must keep winner's own verification, not reference's
    winner_failed = _make_prop(
        "P2", status="FAILED", trust_level="UNVERIFIED", average_score=4.0, code="assert 1 == 2"
    )
    session.proposals = [winner_failed]
    session.winning_proposal_id = "P2"
    session.report = DualFormatReport(
        title="Fallback Reference",
        winning_proposal_id="P2",
        contributors=["Theorist"],
        generations_completed=1,
        total_llm_calls_used=5,
        ste100_plain_english_markdown="Summary.",
        technical_paper_markdown="Paper.",
        final_verification=VerificationArtifact(
            code="assert 1 == 1",
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
        ),
        final_verification_subject="scenario-reference",
        final_verification_caveat="Verifies scenario reference instead.",
    )
    sub2, internal_verified2, wid2, _, trust2 = extract_vpi_submission(session)
    assert wid2 == "P2"
    assert internal_verified2 is False
    assert trust2 == "UNVERIFIED"
    assert sub2.sympy_code == "assert 1 == 2"


# ---------------------------------------------------------------------------
# Issue #60: _check_run_capacity race across await SESSION_LOCK.acquire
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue60_create_session_enforces_run_capacity_after_lock_acquire(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(
        database_url=f"sqlite:///{tmp_path / 'issue60.db'}",
        domain_plugin=PhysicsDomainPlugin(),
    )
    app = app_mod.create_app(domain_plugin=PhysicsDomainPlugin(), store=store)

    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_PER_USER", "1")
    monkeypatch.setenv("VPI_MAX_ACTIVE_RUNS_GLOBAL", "10")
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    monkeypatch.delenv("VPI_WORKER_MODE", raising=False)
    monkeypatch.delenv("ASC_WORKER_MODE", raising=False)

    app_mod.SESSION_TASKS.clear()
    app_mod.SESSION_TASK_OWNERS.clear()
    app_mod.SESSIONS.clear()

    both_at_lock = asyncio.Event()
    arrived = 0
    released_owners: list[str] = []

    class _BarrierLock:
        async def acquire(self, session_id: str, owner: str, ttl_seconds: float = 120.0) -> bool:
            nonlocal arrived
            arrived += 1
            if arrived >= 2:
                both_at_lock.set()
            await asyncio.wait_for(both_at_lock.wait(), timeout=2.0)
            return True

        async def release(self, session_id: str, owner: str) -> None:
            released_owners.append(owner)

        async def is_locked(self, session_id: str) -> bool:
            return False

    monkeypatch.setattr(app_mod, "SESSION_LOCK", _BarrierLock())

    created_tasks: list[asyncio.Task[Any]] = []

    def _fake_start(session_id: str, session: DeliberationSession, **_kw: Any) -> asyncio.Task[Any]:
        async def _sleeper() -> None:
            await asyncio.sleep(60)

        t = asyncio.create_task(_sleeper())
        app_mod.SESSION_TASKS[session_id] = t
        app_mod.SESSION_TASK_OWNERS[session_id] = session.owner_id
        created_tasks.append(t)
        return t

    monkeypatch.setattr(app_mod, "_start_run_task", _fake_start)

    transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
    payload = {
        "problem": "Concurrent auto-run capacity test",
        "scenario_key": "custom",
        "auto_run": True,
        "budget_per_agent": 4,
        "max_generations": 1,
        "llm_config": {"provider": "benchmark"},
    }
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8090") as client:
            r1, r2 = await asyncio.gather(
                client.post("/api/sessions", json=payload),
                client.post("/api/sessions", json=payload),
            )
        statuses = sorted([r1.status_code, r2.status_code])
        assert statuses == [200, 429]
        assert len(created_tasks) == 1
        assert len(released_owners) == 1
    finally:
        for t in created_tasks:
            t.cancel()
        await asyncio.gather(*created_tasks, return_exceptions=True)
        app_mod.SESSION_TASKS.clear()
        app_mod.SESSION_TASK_OWNERS.clear()
        store.close()


# ---------------------------------------------------------------------------
# Issue #61: delete_project(cascade=False) binds self._domain_id on 'legacy'
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_issue61_delete_project_non_cascade_sets_domain_id_on_legacy_project(tmp_path: Path) -> None:
    bio_plugin = VibeDomainPlugin()
    store = PersistenceStore(
        database_url=f"sqlite:///{tmp_path / 'issue61_bio.db'}",
        domain_plugin=bio_plugin,
    )
    try:
        proj = store.create_project(
            title="E. coli Tyrosine Pathway",
            core_question="Relieve feedback inhibition in AroG/TyrA.",
        )
        session = DeliberationSession(
            problem="Relieve feedback inhibition in AroG/TyrA.",
            scenario_key="custom",
            budget_per_agent=6,
            max_generations=1,
            llm_config=LLMConfig(provider="benchmark"),
            pace_seconds=0.0,
            project_id=proj.project_id,
            store=store,
            domain_plugin=bio_plugin,
        )
        ref = ArxivPaper(
            arxiv_id="PMID:12345678",
            title="AroG feedback-resistant mutant",
            authors=["A. Researcher"],
            published="2024-01-01",
            primary_category="bio:MED",
            summary="Study of AroG D146N.",
            url="https://pubmed.ncbi.nlm.nih.gov/12345678/",
        )
        store.upsert_project_reference(proj.project_id, ref)

        result = store.delete_project(proj.project_id, cascade=False)
        assert result["status"] == "deleted"
        assert result["reassigned_sessions"] == 1
        assert result["reassigned_references"] == 1

        legacy = store.get_project("legacy")
        assert legacy is not None
        assert legacy.domain_id == bio_plugin.manifest.domain_id
        assert any(p.project_id == "legacy" for p in store.list_projects())

        reassigned_sessions = store.list_sessions(project_id="legacy")
        assert any(s["session_id"] == session.session_id for s in reassigned_sessions)
        reassigned_refs = store.list_project_references("legacy")
        assert len(reassigned_refs) == 1
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Issue #62: SSE streams terminate on safety_blocked sessions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue62_in_memory_sse_terminates_on_safety_blocked_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(
        database_url=f"sqlite:///{tmp_path / 'issue62_mem.db'}",
        domain_plugin=PhysicsDomainPlugin(),
    )
    app = app_mod.create_app(domain_plugin=PhysicsDomainPlugin(), store=store)
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    monkeypatch.setattr(app_mod, "EVENT_PUBSUB", None)

    try:
        session = DeliberationSession(
            problem="Safety blocked SSE test",
            scenario_key="custom",
            budget_per_agent=6,
            max_generations=1,
            llm_config=LLMConfig(provider="benchmark"),
            pace_seconds=0.0,
            store=store,
            domain_plugin=PhysicsDomainPlugin(),
        )
        # Flip safety_blocked after the endpoint pre-check (inside subscribe) so _event_generator's
        # initial terminal guard is directly exercised without hanging.
        orig_subscribe = session.subscribe

        def _subscribe_and_block() -> Any:
            q = orig_subscribe()
            session.safety_blocked = True
            session.failure_reason = None
            return q

        monkeypatch.setattr(session, "subscribe", _subscribe_and_block)
        session._flush_persistence_sync()
        app_mod._cache_session(session.session_id, session)

        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8090") as client:
            resp = await asyncio.wait_for(
                client.get(f"/api/sessions/{session.session_id}/events"),
                timeout=3.0,
            )
        assert resp.status_code == 200
        assert ": keep-alive" not in resp.text
    finally:
        app_mod.SESSIONS.clear()
        store.close()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue62_pubsub_sse_terminates_after_keepalive_when_safety_blocked_event_missed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(
        database_url=f"sqlite:///{tmp_path / 'issue62_pubsub.db'}",
        domain_plugin=PhysicsDomainPlugin(),
    )
    app = app_mod.create_app(domain_plugin=PhysicsDomainPlugin(), store=store)
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    pubsub = InMemoryPubSub()
    monkeypatch.setattr(app_mod, "EVENT_PUBSUB", pubsub)

    try:
        session = DeliberationSession(
            problem="Safety blocked pubsub SSE test",
            scenario_key="custom",
            budget_per_agent=6,
            max_generations=1,
            llm_config=LLMConfig(provider="benchmark"),
            pace_seconds=0.0,
            store=store,
            domain_plugin=PhysicsDomainPlugin(),
        )
        session._flush_persistence_sync()
        app_mod._cache_session(session.session_id, session)

        # Speed up SSE keep-alive wait_for(queue.get(), timeout=15.0) and flip safety_blocked in DB
        orig_wait_for = asyncio.wait_for

        async def _fast_timeout_and_block(awaitable: Any, timeout: float | None = None) -> Any:
            if timeout == 15.0:
                session.safety_blocked = True
                session.failure_reason = None
                session._flush_persistence_sync()
                return await orig_wait_for(awaitable, timeout=0.02)
            return await orig_wait_for(awaitable, timeout=timeout)

        monkeypatch.setattr(app_mod.asyncio, "wait_for", _fast_timeout_and_block)

        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8090") as client:
            resp = await asyncio.wait_for(
                client.get(f"/api/sessions/{session.session_id}/events"),
                timeout=3.0,
            )
        assert resp.status_code == 200
        assert ": keep-alive" in resp.text
    finally:
        app_mod.SESSIONS.clear()
        monkeypatch.setattr(app_mod, "EVENT_PUBSUB", None)
        store.close()


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue62_in_memory_sse_terminates_after_keepalive_when_safety_blocked_mid_stream(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(
        database_url=f"sqlite:///{tmp_path / 'issue62_mem_mid.db'}",
        domain_plugin=PhysicsDomainPlugin(),
    )
    app = app_mod.create_app(domain_plugin=PhysicsDomainPlugin(), store=store)
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_API_TOKENS", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    monkeypatch.setattr(app_mod, "EVENT_PUBSUB", None)

    try:
        session = DeliberationSession(
            problem="Safety blocked in-memory mid-stream SSE test",
            scenario_key="custom",
            budget_per_agent=6,
            max_generations=1,
            llm_config=LLMConfig(provider="benchmark"),
            pace_seconds=0.0,
            store=store,
            domain_plugin=PhysicsDomainPlugin(),
        )
        session._flush_persistence_sync()
        app_mod._cache_session(session.session_id, session)

        orig_wait_for = asyncio.wait_for

        async def _fast_timeout_and_block(awaitable: Any, timeout: float | None = None) -> Any:
            if timeout == 15.0:
                session.safety_blocked = True
                session.failure_reason = None
                return await orig_wait_for(awaitable, timeout=0.02)
            return await orig_wait_for(awaitable, timeout=timeout)

        monkeypatch.setattr(app_mod.asyncio, "wait_for", _fast_timeout_and_block)

        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8090") as client:
            resp = await asyncio.wait_for(
                client.get(f"/api/sessions/{session.session_id}/events"),
                timeout=3.0,
            )
        assert resp.status_code == 200
        assert ": keep-alive" in resp.text
    finally:
        app_mod.SESSIONS.clear()
        store.close()
