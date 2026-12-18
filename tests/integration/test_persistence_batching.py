"""Integration tests for batched off-loop persistence and verification semaphore concurrency."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from backend import verifier
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore, Row
from backend.schemas import VerificationArtifact


@pytest.mark.asyncio
@pytest.mark.integration
async def test_emit_buffers_and_phase_flushes_in_single_write_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "batch_test.db"
    store = PersistenceStore(f"sqlite:///{db_path}")

    write_rows_calls = 0
    append_event_calls = 0
    append_budget_calls = 0
    upsert_session_calls = 0

    orig_write_rows = store.write_rows
    orig_append_event = store.append_event
    orig_append_budget = store.append_budget_record
    orig_upsert_session = store.upsert_session

    def spy_write_rows(**kwargs: Any) -> None:
        nonlocal write_rows_calls
        write_rows_calls += 1
        orig_write_rows(**kwargs)

    def spy_append_event(session_id: str, event: Any) -> None:
        nonlocal append_event_calls
        append_event_calls += 1
        orig_append_event(session_id, event)

    def spy_append_budget(session_id: str, ledger_seq: int, record: Any) -> None:
        nonlocal append_budget_calls
        append_budget_calls += 1
        orig_append_budget(session_id, ledger_seq, record)

    def spy_upsert_session(**kwargs: Any) -> None:
        nonlocal upsert_session_calls
        upsert_session_calls += 1
        orig_upsert_session(**kwargs)

    monkeypatch.setattr(store, "write_rows", spy_write_rows)
    monkeypatch.setattr(store, "append_event", spy_append_event)
    monkeypatch.setattr(store, "append_budget_record", spy_append_budget)
    monkeypatch.setattr(store, "upsert_session", spy_upsert_session)

    session = DeliberationSession(
        problem="Derive SU(N) k-string tension scaling",
        scenario_key="qcd_k_string",
        budget_per_agent=8,
        max_generations=1,
        search_mode="standard",
        store=store,
        pace_seconds=0.0,
    )
    assert write_rows_calls == 1
    write_rows_calls = 0

    # Intra-phase _emit must buffer without touching SQLite
    session._emit("test_buffered_event", {"k": "v"})
    assert write_rows_calls == 0
    assert append_event_calls == 0

    # Full Phase 1 advances and flushes once in a single write_rows transaction
    await session.advance_one_phase()
    assert write_rows_calls == 1
    assert append_event_calls == 0
    assert append_budget_calls == 0
    assert upsert_session_calls == 0

    restored = DeliberationSession.restore_from_store(session.session_id, store)
    assert restored is not None
    assert restored.phase == session.phase
    assert [e.seq for e in restored.events] == [e.seq for e in session.events]
    assert len(restored.budget.ledger) == len(session.budget.ledger)
    assert [p.proposal_id for p in restored.proposals] == [p.proposal_id for p in session.proposals]
    assert set(restored.mcts.nodes.keys()) == set(session.mcts.nodes.keys())
    store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_flush_requeues_batch_on_write_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'requeue_test.db'}")
    session = DeliberationSession(
        problem="Test requeue behavior",
        scenario_key="qcd_k_string",
        budget_per_agent=5,
        max_generations=1,
        store=store,
        pace_seconds=0.0,
    )

    session._emit("important_event", {"ok": True})
    orig_write_rows = store.write_rows
    fail_once = True

    def flaky_write_rows(
        *,
        session_row: Row | None = None,
        event_rows: Any = (),
        ledger_rows: Any = (),
        node_rows: Any = (),
    ) -> None:
        nonlocal fail_once
        if fail_once:
            fail_once = False
            raise RuntimeError("transient db error")
        orig_write_rows(
            session_row=session_row,
            event_rows=event_rows,
            ledger_rows=ledger_rows,
            node_rows=node_rows,
        )

    monkeypatch.setattr(store, "write_rows", flaky_write_rows)

    with pytest.raises(RuntimeError, match="transient db error"):
        await session._flush_persistence()

    # Next flush succeeds and preserves the requeued event
    await session._flush_persistence()
    restored = DeliberationSession.restore_from_store(session.session_id, store)
    assert restored is not None
    assert any(ev.event_type == "important_event" for ev in restored.events)
    store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_verification_semaphore_caps_concurrency(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("VPI_MAX_CONCURRENT_VERIFICATIONS", "2")
    monkeypatch.setattr(verifier, "VERIFICATION_QUEUE_WARN_SECONDS", 0.01)
    verifier.reset_verification_semaphore()

    lock = threading.Lock()
    active = 0
    peak_active = 0

    def slow_dummy_runner(
        sympy_code: str,
        cadabra_code: str = "",
        lean4_code: str = "",
        timeout_seconds: float = 5.0,
        repair_attempts: int = 0,
        patched_by: str | None = None,
    ) -> VerificationArtifact:
        nonlocal active, peak_active
        with lock:
            active += 1
            peak_active = max(peak_active, active)
        try:
            time.sleep(0.05)
        finally:
            with lock:
                active -= 1
        return VerificationArtifact(code=sympy_code, status="VERIFIED")

    with caplog.at_level(logging.WARNING, logger="backend.verifier"):
        results = await asyncio.gather(
            *[
                verifier.run_verification_suite_async(
                    f"assert {i} == {i}", runner=slow_dummy_runner
                )
                for i in range(8)
            ]
        )

    verifier.reset_verification_semaphore()
    assert len(results) == 8
    assert all(r.status == "VERIFIED" for r in results)
    assert 1 <= peak_active <= 2
    assert peak_active == 2
    assert any("concurrency semaphore" in r.message for r in caplog.records)
