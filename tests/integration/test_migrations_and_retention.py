"""Integration tests for versioned SQLite/PG migrations, indexes, and TTL session pruning."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore


@pytest.mark.integration
def test_migrations_are_idempotent_and_create_indexes(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'migrations.db'}"
    store = PersistenceStore(db_url)
    try:
        applied = store.applied_migrations()
        assert "001_initial_schema" in applied
        assert "002_indexes" in applied
        assert "005_researcher_roster" in applied

        with store._connect() as conn:
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
            indexes = {str(r[0]) for r in cur.fetchall()}

        assert "idx_vpi_sessions_updated_at" in indexes
        assert "idx_vpi_world_events_session_seq" in indexes
        assert "idx_vpi_budget_ledger_session_seq" in indexes
        assert "idx_vpi_mcts_checkpoints_session_depth" in indexes
        assert "idx_vpi_researchers_active" in indexes

        # Re-running migrations or reopening the store must be a no-op
        assert store.apply_migrations() == []
        store2 = PersistenceStore(db_url)
        try:
            assert store2.applied_migrations() == applied
        finally:
            store2.close()
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_prune_expired_sessions_cascades_and_preserves_recent_or_active(
    tmp_path: Path,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'ttl.db'}")
    try:
        s_old_done = DeliberationSession(
            problem="Old completed session",
            scenario_key="qcd_k_string",
            budget_per_agent=6,
            max_generations=1,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
        )
        await s_old_done.run_all()

        s_old_active = DeliberationSession(
            problem="Old incomplete session",
            scenario_key="qcd_k_string",
            budget_per_agent=6,
            max_generations=1,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
        )
        await s_old_active.advance_one_phase()

        s_recent_done = DeliberationSession(
            problem="Recent completed session",
            scenario_key="qcd_k_string",
            budget_per_agent=6,
            max_generations=1,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
        )
        await s_recent_done.run_all()

        old_ts = (datetime.now(UTC) - timedelta(days=30)).isoformat()
        with store._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE vpi_sessions SET updated_at = ? WHERE session_id IN (?, ?)",
                (old_ts, s_old_done.session_id, s_old_active.session_id),
            )

        # Default pruning deletes only old completed sessions + child rows
        pruned_completed = store.prune_expired_sessions(max_age_days=7)
        assert pruned_completed == 1
        assert store.load_session_record(s_old_done.session_id) is None
        assert store.load_events(s_old_done.session_id) == []
        assert store.load_budget_ledger(s_old_done.session_id) == []
        assert store.load_mcts_nodes(s_old_done.session_id) == []

        assert store.load_session_record(s_old_active.session_id) is not None
        assert store.load_session_record(s_recent_done.session_id) is not None

        # With include_incomplete=True, old incomplete session is pruned while recent survives
        pruned_incomplete = store.prune_expired_sessions(
            max_age_days=7, include_incomplete=True
        )
        assert pruned_incomplete == 1
        assert store.load_session_record(s_old_active.session_id) is None
        assert store.load_session_record(s_recent_done.session_id) is not None
    finally:
        store.close()
