"""End-to-end and persistence tests for Beam Search and Sequential Halving modes."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.scenarios import PRESET_SCENARIOS
from backend.schemas import PhaseId


@pytest.mark.e2e
async def test_beam_search_full_deliberation_and_hydration(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'beam.db'}")
    try:
        session = DeliberationSession(
            problem=PRESET_SCENARIOS[0]["problem"],
            scenario_key="qcd_k_string",
            budget_per_agent=20,
            max_generations=2,
            search_mode="beam_search",
            beam_width=2,
            pace_seconds=0.0,
            store=store,
        )
        await session.run_all()

        assert session.phase == PhaseId.COMPLETED
        assert session.report is not None
        assert session.winning_proposal_id is not None

        event_types = [ev.event_type for ev in session.events]
        assert "beam_search_step" in event_types
        assert "beam_pruned" in event_types
        assert any(p.proposal_id.startswith("P-BEAM-D1-") for p in session.proposals)

        # Verify restart hydration preserves beam_width and completion state.
        restored = DeliberationSession.restore_from_store(session.session_id, store, pace_seconds=0.0)
        assert restored is not None
        assert restored.search_mode == "beam_search"
        assert restored.beam_width == 2
        assert restored._search_batch_completed is True
        assert restored.phase == PhaseId.COMPLETED
    finally:
        store.close()


@pytest.mark.e2e
async def test_sequential_halving_full_deliberation_and_hydration(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'halving.db'}")
    try:
        session = DeliberationSession(
            problem=PRESET_SCENARIOS[1]["problem"],
            scenario_key="black_hole_page_curve",
            budget_per_agent=20,
            max_generations=2,
            search_mode="sequential_halving",
            pace_seconds=0.0,
            store=store,
        )
        await session.run_all()

        assert session.phase == PhaseId.COMPLETED
        assert session.report is not None
        assert session.winning_proposal_id is not None

        halving_events = [ev for ev in session.events if ev.event_type == "halving_round_completed"]
        assert halving_events, "Expected at least one halving_round_completed event"
        assert len(halving_events[-1].payload["survivor_ids"]) == 1

        restored = DeliberationSession.restore_from_store(session.session_id, store, pace_seconds=0.0)
        assert restored is not None
        assert restored.search_mode == "sequential_halving"
        assert restored._search_batch_completed is True
        assert restored.phase == PhaseId.COMPLETED
    finally:
        store.close()
