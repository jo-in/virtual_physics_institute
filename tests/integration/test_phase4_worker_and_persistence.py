from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest

from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.schemas import DEFAULT_ROSTER, MCTSNodeCheckpoint, PhaseId
from backend.worker import DeliberationWorker, InMemoryJobQueue


class _ShortTtlLock:
    """In-memory lock honoring sub-second TTLs for heartbeat renewal tests."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[str, float]] = {}
        self.renew_calls: int = 0
        self.locked_past_initial_ttl: bool = False

    async def acquire(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        now = time.monotonic()
        entry = self._locks.get(session_id)
        if entry is not None and entry[1] > now:
            return False
        self._locks[session_id] = (owner, now + ttl_seconds)
        return True

    async def renew(self, session_id: str, owner: str, ttl_seconds: float = 300.0) -> bool:
        now = time.monotonic()
        entry = self._locks.get(session_id)
        if entry is None or entry[0] != owner or entry[1] <= now:
            return False
        self._locks[session_id] = (owner, now + ttl_seconds)
        self.renew_calls += 1
        return True

    async def release(self, session_id: str, owner: str) -> None:
        entry = self._locks.get(session_id)
        if entry is not None and entry[0] == owner:
            del self._locks[session_id]

    async def is_locked(self, session_id: str) -> bool:
        entry = self._locks.get(session_id)
        return entry is not None and entry[1] > time.monotonic()


@pytest.mark.integration
def test_worker_lock_renewal_heartbeat_keeps_lock_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'worker.db'}")
    store.init_db()
    lock = _ShortTtlLock()
    queue = InMemoryJobQueue()
    initial_ttl = 0.18
    worker = DeliberationWorker(
        store=store,
        queue=queue,
        lock=lock,
        lock_ttl_seconds=initial_ttl,
        pace_seconds=0.0,
    )

    class _SlowSession:
        def __init__(self) -> None:
            self.phase = PhaseId.IDLE
            self.failure_reason: str | None = None
            self.calls = 0

        async def advance_one_phase(self) -> None:
            self.calls += 1
            await asyncio.sleep(0.12)
            if self.calls == 2:
                # 0.24s elapsed > 0.18s initial TTL; lock must still be held via heartbeat
                lock.locked_past_initial_ttl = await lock.is_locked("sess-hb")
            if self.calls >= 3:
                self.phase = PhaseId.COMPLETED

        def mark_cancelled(self, reason: str, flush: bool = True) -> None:
            self.phase = PhaseId.COMPLETED

        def mark_failed(self, reason: str) -> None:
            self.phase = PhaseId.COMPLETED

        async def _flush_persistence(self) -> None:
            return None

    fake_session = _SlowSession()
    monkeypatch.setattr(
        DeliberationSession,
        "restore_from_store",
        classmethod(lambda cls, **kwargs: fake_session),
    )

    outcome = asyncio.run(worker.execute_session_job("sess-hb"))
    assert outcome == "completed"
    assert lock.locked_past_initial_ttl is True
    assert lock.renew_calls >= 2
    assert asyncio.run(lock.is_locked("sess-hb")) is False
    store.close()


@pytest.mark.integration
def test_list_sessions_total_capacity_uses_custom_roster_size(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'sessions.db'}")
    store.init_db()

    store.upsert_session(
        session_id="sess-custom",
        problem="Custom roster problem",
        scenario_key="qcd_k_string",
        phase="orientation",
        generation=0,
        max_generations=3,
        budget_per_agent=10,
        search_mode="mcts",
        mcts_rollouts=2,
        exploration_c=1.4,
        decorrelation_preset="standard",
        redacted_config={},
        runtime_state={"agents": {"a1": {}, "a2": {}, "a3": {}}},
    )
    store.upsert_session(
        session_id="sess-default",
        problem="Default roster problem",
        scenario_key="qcd_k_string",
        phase="idle",
        generation=0,
        max_generations=3,
        budget_per_agent=10,
        search_mode="mcts",
        mcts_rollouts=2,
        exploration_c=1.4,
        decorrelation_preset="standard",
        redacted_config={},
        runtime_state={},
    )

    sessions = {s["session_id"]: s for s in store.list_sessions(limit=10)}
    assert sessions["sess-custom"]["total_capacity"] == 30
    assert sessions["sess-default"]["total_capacity"] == 10 * len(DEFAULT_ROSTER)
    store.close()


@pytest.mark.integration
def test_upsert_mcts_node_round_trip(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'mcts.db'}")
    store.init_db()
    store.upsert_session(
        session_id="sess-mcts",
        problem="MCTS round-trip",
        scenario_key="qcd_k_string",
        phase="orientation",
        generation=0,
        max_generations=2,
        budget_per_agent=5,
        search_mode="mcts",
        mcts_rollouts=2,
        exploration_c=1.4,
        decorrelation_preset="standard",
        redacted_config={},
        runtime_state={},
    )

    node = MCTSNodeCheckpoint(
        node_id="node-1",
        session_id="sess-mcts",
        parent_node_id=None,
        children_ids=["node-2"],
        branch_label="root",
        proposal_id="prop-1",
        author_id="agent-1",
        author_name="Dr. Test",
        depth=0,
        visits=1,
        total_value=0.8,
        mean_value=0.8,
        prior_score=0.6,
        uct_score=1.1,
        verification_status="VERIFIED",
        pruned=False,
        is_manual_fork=False,
        fork_directive="",
        blackboard_snapshot={"claims": 1},
        proposal_snapshot={"title": "Test"},
    )
    store.upsert_mcts_node(node)

    loaded = store.load_mcts_nodes("sess-mcts")
    assert len(loaded) == 1
    assert loaded[0].node_id == "node-1"
    assert loaded[0].children_ids == ["node-2"]
    assert loaded[0].visits == 1
    assert loaded[0].blackboard_snapshot == {"claims": 1}

    updated = node.model_copy(update={"visits": 5, "total_value": 4.5, "mean_value": 0.9})
    store.upsert_mcts_node(updated)

    reloaded = store.load_mcts_nodes("sess-mcts")
    assert len(reloaded) == 1
    assert reloaded[0].visits == 5
    assert reloaded[0].total_value == pytest.approx(4.5)
    assert reloaded[0].mean_value == pytest.approx(0.9)
    store.close()
