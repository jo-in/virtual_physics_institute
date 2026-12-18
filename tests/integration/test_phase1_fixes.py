"""Integration tests for Phase 1 review fixes."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.schemas import DEFAULT_ROSTER, AgentProfile, LLMConfig, PhaseId, ZoneId


@pytest.mark.integration
async def test_restore_from_store_preserves_historical_roster_after_soft_delete_and_addition(
    tmp_path: Path,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'restore_roster.db'}")
    try:
        session = DeliberationSession(
            problem="Derive Hawking temperature from Euclidean path integral",
            scenario_key="bh_entropy",
            budget_per_agent=8,
            pace_seconds=0.0,
            store=store,
        )
        session.budget.consume(
            agent_id="scholar_1",
            phase="grounding_brainstorm",
            generation=1,
            purpose="historical-call",
            provider="benchmark",
            model="benchmark-v1",
        )
        await session._flush_persistence()

        assert store.soft_delete_researcher("scholar_1") is True
        store.upsert_researcher(
            AgentProfile(
                agent_id="late_joiner",
                name="Dr. Late Joiner",
                role_title="Late Theorist",
                specialty="Added after session creation",
                home_zone=ZoneId.CHALKBOARD,
                is_scholar=False,
                avatar_color="#38bdf8",
                initials="LJ",
            )
        )

        restored = DeliberationSession.restore_from_store(session.session_id, store)
        assert restored is not None
        assert "scholar_1" in restored.agents
        assert "scholar_1" in restored.budget._used
        assert restored.budget.used("scholar_1") == 1
        assert "late_joiner" not in restored.agents
        assert "late_joiner" not in restored.budget._used
    finally:
        store.close()


@pytest.mark.integration
async def test_full_session_completes_with_only_scholar2_and_referee(
    tmp_path: Path,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'scholar2_referee.db'}")
    try:
        minimal_roster = [
            p.model_copy(deep=True)
            for p in DEFAULT_ROSTER
            if p.agent_id in {"scholar_2", "referee"}
        ]
        assert len(minimal_roster) == 2

        session = DeliberationSession(
            problem="Test minimal roster deliberation",
            scenario_key="bh_entropy",
            budget_per_agent=12,
            max_generations=2,
            mcts_rollouts=0,
            pace_seconds=0.0,
            roster=minimal_roster,
            store=store,
        )
        await session.run_all()

        assert session.phase == PhaseId.COMPLETED
        assert len(session.proposals) >= 1
        assert session.winning_proposal_id is not None
        assert session.report is not None
    finally:
        store.close()


@pytest.mark.integration
async def test_run_extra_mcts_rollouts_flushes_budget_on_live_fallback_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'mcts_flush.db'}")
    try:
        session = DeliberationSession(
            problem="Custom live problem for MCTS flush test",
            scenario_key="custom",
            budget_per_agent=8,
            mcts_rollouts=2,
            llm_config=LLMConfig(provider="openai", model="gpt-4o", api_key="sk-test"),
            pace_seconds=0.0,
            store=store,
        )

        async def _boom(*_args: object, **_kwargs: object) -> str:
            raise RuntimeError("simulated provider outage")

        monkeypatch.setattr(session.llm, "_dispatch_with_retry", _boom)

        nodes = await session.run_extra_mcts_rollouts(count=1)
        assert nodes == []

        ledger = store.load_budget_ledger(session.session_id)
        assert len(ledger) >= 1
        assert any(rec.purpose.startswith("MCTS Rollout #1") for rec in ledger)
    finally:
        store.close()


@pytest.mark.integration
async def test_manual_fork_uses_referee_scoring_instead_of_hardcoded_9_35(
    tmp_path: Path,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'manual_fork.db'}")
    try:
        session = DeliberationSession(
            problem="Derive Hawking temperature",
            scenario_key="bh_entropy",
            budget_per_agent=8,
            pace_seconds=0.0,
            store=store,
        )
        session.mcts.ensure_root(session.problem, session._blackboard_dict())

        referee_before = session.budget.used("referee")
        node = await session.fork_from_checkpoint(
            "root",
            branch_directive="Explore Euclidean conical singularity condition",
        )
        assert node.proposal_snapshot is not None
        assert node.proposal_snapshot["average_score"] != 9.35
        assert node.proposal_snapshot["average_score"] == 7.5
        assert session.budget.used("referee") == referee_before + 1
    finally:
        store.close()
