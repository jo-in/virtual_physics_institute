"""Integration tests against real PostgreSQL when VPI_TEST_POSTGRES_URL is set."""

from __future__ import annotations

import asyncio
import os
from typing import Any

import pytest

from backend.orchestrator import DeliberationSession
from backend.persistence import _PRUNE_DELETE_STATEMENTS, PersistenceStore


def _postgres_dsn() -> str:
    dsn = os.environ.get("VPI_TEST_POSTGRES_URL", "").strip()
    if not dsn:
        pytest.skip("VPI_TEST_POSTGRES_URL is not set")
    return dsn


def _delete_sessions(store: PersistenceStore, session_ids: list[str]) -> None:
    if not session_ids:
        return
    rows: list[tuple[Any, ...]] = [(sid,) for sid in session_ids]
    with store._connect() as conn:
        cur = conn.cursor()
        for stmt in _PRUNE_DELETE_STATEMENTS:
            cur.executemany(store._q(stmt), rows)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_postgres_roundtrip_write_rows_and_hydration() -> None:
    dsn = _postgres_dsn()
    store = PersistenceStore(dsn)
    created_ids: list[str] = []
    try:
        assert store.backend == "postgresql"
        assert store.ping() is True
        applied = set(store.applied_migrations())
        assert {"001_initial_schema", "002_indexes"}.issubset(applied)

        session = DeliberationSession(
            problem="Derive SU(N) k-string scaling law",
            scenario_key="qcd_k_string",
            budget_per_agent=8,
            max_generations=1,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
        )
        created_ids.append(session.session_id)
        await session.advance_one_phase()
        await session.advance_one_phase()
        store.close()

        store_restarted = PersistenceStore(dsn)
        try:
            restored = DeliberationSession.restore_from_store(
                session.session_id, store_restarted, pace_seconds=0.0
            )
            assert restored is not None
            assert restored.phase == session.phase
            assert [e.seq for e in restored.events] == [e.seq for e in session.events]
            assert len(restored.budget.ledger) == len(session.budget.ledger)
            assert [p.proposal_id for p in restored.proposals] == [
                p.proposal_id for p in session.proposals
            ]
            assert set(restored.mcts.nodes.keys()) == set(session.mcts.nodes.keys())
            _delete_sessions(store_restarted, created_ids)
        finally:
            store_restarted.close()
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_postgres_concurrent_writes() -> None:
    dsn = _postgres_dsn()
    store = PersistenceStore(dsn)
    created_ids: list[str] = []
    try:
        sessions = [
            DeliberationSession(
                problem=f"Concurrent problem {idx}",
                scenario_key="qcd_k_string",
                budget_per_agent=6,
                max_generations=1,
                search_mode="standard",
                store=store,
                pace_seconds=0.0,
            )
            for idx in range(4)
        ]
        created_ids = [s.session_id for s in sessions]

        await asyncio.gather(*(s.advance_one_phase() for s in sessions))
        for s in sessions:
            rec = store.load_session_record(s.session_id)
            assert rec is not None
            assert rec["phase"] == s.phase.value
    finally:
        _delete_sessions(store, created_ids)
        store.close()
