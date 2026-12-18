"""Integration / end-to-end tests: winner validity, malformed LLM payloads, run-task failure handling, eviction and failure persistence."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from backend import app as app_module
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.schemas import PhaseId


def _session(**kwargs: Any) -> DeliberationSession:
    params: dict[str, Any] = {
        "problem": "Derive SU(N) k-string scaling",
        "scenario_key": "qcd_k_string",
        "budget_per_agent": 25,
        "max_generations": 2,
        "pace_seconds": 0.0,
    }
    params.update(kwargs)
    return DeliberationSession(**params)


@pytest.fixture(autouse=True)
def _clean_registries() -> Any:
    app_module.SESSIONS.clear()
    app_module.SESSION_TASKS.clear()
    yield
    app_module.SESSIONS.clear()
    app_module.SESSION_TASKS.clear()


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_phase4_never_crowns_a_failed_proposal_and_report_carries_caveat() -> None:
    s = _session(search_mode="standard", max_generations=1)
    await s.advance_one_phase()  # phase 1
    await s.advance_one_phase()  # phase 2
    await s.advance_one_phase()  # phase 3
    for prop in s.proposals:
        prop.verification.status = "FAILED"

    await s.advance_one_phase()  # phase 4
    assert s.winning_proposal_id is None
    tally = next(e for e in s.events if e.event_type == "vote_tallied")
    assert tally.payload["winning_proposal_id"] is None

    await s.advance_one_phase()  # phase 5: must not crash on a winner-less session
    assert s.report is not None
    assert "No proposal passed multi-prover verification" in s.report.final_verification_caveat
    assert s.winning_proposal_id == s.report.winning_proposal_id


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_benchmark_run_winner_is_valid() -> None:
    s = _session()
    await s.run_all()
    winner = next(p for p in s.proposals if p.proposal_id == s.winning_proposal_id)
    assert not winner.pruned and winner.verification.status != "FAILED"


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_full_run_survives_malformed_llm_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    s = _session()
    original = s.llm.call_agent_json

    async def _corrupting(**kwargs: Any) -> Any:
        data, record = await original(**kwargs)
        purpose = kwargs["purpose"]
        if "Critique" in purpose:
            data = {**data, "target_step_number": "two", "objection": ["not", "a", "string"], "resolved": "maybe"}
        elif "Ballot" in purpose:
            data = {"ballots": "garbage"}
        elif "Ansatz" in purpose or "Expansion" in purpose:
            data = {**data, "steps": "nope", "assumptions": 5}
        return data, record

    monkeypatch.setattr(s.llm, "call_agent_json", _corrupting)
    await s.run_all()
    assert s.phase == PhaseId.COMPLETED and s.report is not None
    assert s.critiques and all(isinstance(c.target_step_number, int) for c in s.critiques)
    assert s.votes and all(1.0 <= v.mathematical_consistency <= 10.0 for v in s.votes)


@pytest.mark.asyncio
@pytest.mark.integration
async def test_failed_run_task_marks_session_failed_without_leaking_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = _session()
    app_module.SESSIONS[s.session_id] = s

    async def _boom() -> None:
        raise RuntimeError("secret-internal-detail /etc/passwd")

    monkeypatch.setattr(s, "run_all", _boom)
    task = app_module._start_run_task(s.session_id, s)
    with pytest.raises(RuntimeError):
        await task
    await asyncio.sleep(0)  # let the done-callback run

    failed = [e for e in s.events if e.event_type == "session_failed"]
    assert len(failed) == 1
    assert "secret-internal-detail" not in str(failed[0].payload)
    assert s.failure_reason is not None
    assert s.session_id not in app_module.SESSIONS
    assert s.session_id not in app_module.SESSION_TASKS
    assert s.snapshot()["failure_reason"] == s.failure_reason


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_completed_run_task_is_evicted_and_cancelled_task_is_not_reported() -> None:
    s = _session()
    app_module.SESSIONS[s.session_id] = s
    await app_module._start_run_task(s.session_id, s)
    await asyncio.sleep(0)
    assert s.phase == PhaseId.COMPLETED
    assert s.session_id not in app_module.SESSIONS
    assert s.session_id not in app_module.SESSION_TASKS
    assert not any(e.event_type == "session_failed" for e in s.events)

    c = _session()
    app_module.SESSIONS[c.session_id] = c
    c.pace_seconds = 5.0
    task = app_module._start_run_task(c.session_id, c)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0)
    assert c.failure_reason is None
    assert not any(e.event_type == "session_failed" for e in c.events)


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_failure_is_persisted_restored_and_cleared_on_rerun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'fail.db'}")
    s = _session(store=store)
    app_module.SESSIONS[s.session_id] = s

    async def _boom() -> None:
        raise RuntimeError("x")

    monkeypatch.setattr(s, "run_all", _boom)
    with pytest.raises(RuntimeError):
        await app_module._start_run_task(s.session_id, s)
    await asyncio.sleep(0)

    restored = DeliberationSession.restore_from_store(s.session_id, store, pace_seconds=0.0)
    assert restored is not None and restored.failure_reason == s.failure_reason

    await restored.run_all()  # an explicit rerun clears the failure and completes
    assert restored.failure_reason is None and restored.phase == PhaseId.COMPLETED


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_custom_benchmark_session_labels_benchmark_only_notice_and_caveat() -> None:
    s = DeliberationSession(
        problem="Derive the Casimir energy between parallel conducting plates in 3+1D.",
        scenario_key="custom",
        max_generations=1,
        search_mode="standard",
        pace_seconds=0.0,
    )
    assert s.is_preset_scenario is False
    assert "Benchmark-only demonstration" in s.benchmark_only_notice
    assert "Benchmark-only demonstration" in s.snapshot()["benchmark_only_notice"]

    await s.run_all()
    assert s.report is not None
    assert "Benchmark-only demonstration" in s.report.final_verification_caveat
