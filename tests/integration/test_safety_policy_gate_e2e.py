"""Integration tests for SafetyPolicyGate checkpoints in Phases 0, 2, and 5 and HTTP 403 suppression."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend import app as app_mod
from backend.core.contracts import SafetyDecision, SafetyVerdict
from backend.core.safety import SafetyGateBlockedError
from backend.domains.physics.plugin import PhysicsDomainPlugin
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.schemas import PhaseId


class _PhaseBlockingGate:
    def __init__(self, *, block_phase: str, rule_id: str = "hazard-01") -> None:
        self.block_phase = block_phase
        self.rule_id = rule_id
        self.seen_phases: list[str] = []

    def evaluate(
        self,
        *,
        session_id: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        del session_id, payload
        self.seen_phases.append(phase)
        if phase == self.block_phase:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id=self.rule_id,
                reason=f"Blocked hazardous content in {phase}",
            )
        return SafetyDecision(verdict=SafetyVerdict.ALLOW, rule_id="ok", reason="allowed")


class _GatedPhysicsPlugin(PhysicsDomainPlugin):
    def __init__(self, gate: Any) -> None:
        super().__init__()
        self._custom_gate = gate

    @property
    def safety_gate(self) -> Any:
        return self._custom_gate


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize(
    "block_phase",
    ["phase0_intake", "formalize_and_verify", "synthesize_and_publish"],
)
async def test_safety_gate_blocks_at_phase_checkpoints_and_suppresses_partial_report(
    tmp_path: Path,
    block_phase: str,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / f'safety_{block_phase}.db'}")
    gate = _PhaseBlockingGate(block_phase=block_phase, rule_id=f"block-{block_phase}")
    plugin = _GatedPhysicsPlugin(gate)
    try:
        session = DeliberationSession(
            problem="Large-Nc QCD confining k-string tension",
            scenario_key="qcd_k_string",
            budget_per_agent=8,
            max_generations=1,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
            domain_plugin=plugin,
        )
        with pytest.raises(SafetyGateBlockedError) as exc_info:
            await session.run_all()

        assert exc_info.value.phase == block_phase
        assert exc_info.value.rule_id == f"block-{block_phase}"
        assert session.safety_blocked is True
        assert session.report is None
        assert session.phase != PhaseId.COMPLETED
        assert any(ev.event_type == "safety_gate_blocked" for ev in session.events)

        # Persisted audit log contains the BLOCK record.
        audits = store.list_safety_audits(session.session_id)
        assert any(a.phase == block_phase and a.verdict == SafetyVerdict.BLOCK for a in audits)

        # Rehydrated session preserves safety_blocked state and continues rejecting advance.
        restored = DeliberationSession.restore_from_store(
            session.session_id, store, domain_plugin=plugin
        )
        assert restored is not None
        assert restored.safety_blocked is True
        assert restored.report is None
        with pytest.raises(SafetyGateBlockedError):
            await restored.advance_one_phase()
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_safety_blocked_session_http_endpoints_return_403(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'safety_http.db'}")
    gate = _PhaseBlockingGate(block_phase="formalize_and_verify", rule_id="bio-hazard-42")
    plugin = _GatedPhysicsPlugin(gate)
    orig_store = app_mod.STORE
    try:
        gated_app = app_mod.create_app(plugin)
        app_mod.set_persistence_store(store)
        transport = httpx.ASGITransport(app=gated_app, client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            created = await client.post(
                "/api/sessions",
                json={
                    "problem": "Test safety blocked API",
                    "scenario_key": "qcd_k_string",
                    "budget_per_agent": 8,
                    "max_generations": 1,
                    "search_mode": "standard",
                    "auto_run": False,
                },
            )
            assert created.status_code == 200
            sid = created.json()["session_id"]

            # Phase 1 passes (ALLOW)
            p1 = await client.post(f"/api/sessions/{sid}/advance")
            assert p1.status_code == 200

            # Clear in-memory cache to verify _get_or_restore_session_async preserves domain_plugin.
            app_mod.SESSIONS.clear()

            # Phase 2 hits BLOCK -> HTTP 403 with error_code="safety_blocked"
            p2 = await client.post(f"/api/sessions/{sid}/advance")
            assert p2.status_code == 403
            body = p2.json()
            assert body["error_code"] == "safety_blocked"
            assert body["rule_id"] == "bio-hazard-42"

            # Partial report, report.md, resume?auto_run=true, mcts-rollout, fork, and directive must all return 403
            partial = await client.post(f"/api/sessions/{sid}/partial-report")
            assert partial.status_code == 403
            assert partial.json()["error_code"] == "safety_blocked"

            report_md = await client.get(f"/api/sessions/{sid}/report.md")
            assert report_md.status_code == 403
            assert report_md.json()["error_code"] == "safety_blocked"

            resumed = await client.post(f"/api/sessions/{sid}/resume?auto_run=true")
            assert resumed.status_code == 403
            assert resumed.json()["error_code"] == "safety_blocked"

            mcts_resp = await client.post(f"/api/sessions/{sid}/mcts-rollout", json={"rollouts": 1})
            assert mcts_resp.status_code == 403
            assert mcts_resp.json()["error_code"] == "safety_blocked"

            fork_resp = await client.post(
                f"/api/sessions/{sid}/fork",
                json={"parent_node_id": "root", "branch_directive": "bypass attempt"},
            )
            assert fork_resp.status_code == 403
            assert fork_resp.json()["error_code"] == "safety_blocked"

            dir_resp = await client.post(
                f"/api/sessions/{sid}/directive",
                json={"directive": "bypass attempt"},
            )
            assert dir_resp.status_code == 403
            assert dir_resp.json()["error_code"] == "safety_blocked"

            events_resp = await client.get(f"/api/sessions/{sid}/events")
            assert events_resp.status_code == 403
            assert events_resp.json()["error_code"] == "safety_blocked"

            # Snapshot redacts generated proposals/critiques/report/tree when safety_blocked
            snap_resp = await client.get(f"/api/sessions/{sid}")
            assert snap_resp.status_code == 200
            snap = snap_resp.json()
            assert snap["safety_blocked"] is True
            assert snap["proposals"] == []
            assert snap["critiques"] == []
            assert snap["report"] is None
            assert snap["mcts_tree"]["nodes"] == {}
    finally:
        app_mod.create_app(PhysicsDomainPlugin())
        app_mod.set_persistence_store(orig_store)
        store.close()
