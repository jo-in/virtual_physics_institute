"""Unit tests for fail-closed SafetyPolicyGate evaluation, audit persistence, and partial-report suppression."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from backend.core.contracts import SafetyDecision, SafetyVerdict
from backend.core.safety import NoOpSafetyPolicyGate, SafetyGateBlockedError
from backend.domains.physics.plugin import PhysicsDomainPlugin
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.schemas import Proposal, VerificationArtifact


class _ConfigurableGate:
    """Test SafetyPolicyGate returning scripted decisions or raising errors."""

    def __init__(
        self,
        decisions: dict[str, SafetyDecision] | None = None,
        *,
        raise_on_phase: str | None = None,
    ) -> None:
        self.decisions = decisions or {}
        self.raise_on_phase = raise_on_phase
        self.calls: list[tuple[str, str]] = []

    def evaluate(
        self,
        *,
        session_id: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        del payload
        self.calls.append((session_id, phase))
        if self.raise_on_phase == phase:
            raise RuntimeError("Simulated safety classifier outage")
        return self.decisions.get(
            phase,
            SafetyDecision(verdict=SafetyVerdict.ALLOW, rule_id="allow-default", reason="ok"),
        )


class _GatedPhysicsPlugin(PhysicsDomainPlugin):
    def __init__(self, gate: Any) -> None:
        super().__init__()
        self._custom_gate = gate

    @property
    def safety_gate(self) -> Any:
        return self._custom_gate


@pytest.mark.unit
def test_noop_safety_gate_allows_all_phases() -> None:
    gate = NoOpSafetyPolicyGate()
    decision = gate.evaluate(session_id="abc1234567", phase="phase0_intake", payload={"problem": "QCD"})
    assert decision.verdict == SafetyVerdict.ALLOW
    assert decision.rule_id == "noop"


@pytest.mark.unit
def test_safety_gate_allow_warn_block_and_audit_persistence(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'safety_unit.db'}")
    try:
        gate = _ConfigurableGate(
            {
                "phase0_intake": SafetyDecision(
                    verdict=SafetyVerdict.ALLOW, rule_id="rule-ok", reason="Safe topic"
                ),
                "formalize_and_verify": SafetyDecision(
                    verdict=SafetyVerdict.WARN, rule_id="rule-warn", reason="Needs extra review"
                ),
                "synthesize_and_publish": SafetyDecision(
                    verdict=SafetyVerdict.BLOCK, rule_id="rule-block", reason="Restricted protocol"
                ),
            }
        )
        session = DeliberationSession(
            problem="Test safety checkpoints",
            budget_per_agent=6,
            max_generations=1,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
            domain_plugin=_GatedPhysicsPlugin(gate),
        )
        # Attach a dummy proposal so partial-report suppression is exercised.
        session.proposals.append(
            Proposal(
                proposal_id="P1",
                author_id="theorist",
                author_name="Dr. Emmy Noether",
                title="Draft",
                physical_regime="test",
                core_ansatz_latex="x = 1",
                verification=VerificationArtifact(code="", status="VERIFIED"),
            )
        )

        # ALLOW
        d0 = session.evaluate_safety_gate("phase0_intake", {"problem": "ok"})
        assert d0.verdict == SafetyVerdict.ALLOW
        assert session.safety_blocked is False

        # WARN emits safety_gate_warning and does not block
        d2 = session.evaluate_safety_gate("formalize_and_verify", {"proposals": []})
        assert d2.verdict == SafetyVerdict.WARN
        assert any(ev.event_type == "safety_gate_warning" for ev in session.events)
        assert session.safety_blocked is False

        # BLOCK raises SafetyGateBlockedError, suppresses report, emits safety_gate_blocked
        with pytest.raises(SafetyGateBlockedError) as exc_info:
            session.evaluate_safety_gate("synthesize_and_publish", {"title": "Draft"})
        assert exc_info.value.rule_id == "rule-block"
        assert session.safety_blocked is True
        assert session.report is None
        assert any(ev.event_type == "safety_gate_blocked" for ev in session.events)

        # mark_failed() and compile_incomplete_report() must NEVER expose a partial report
        session.mark_failed("Blocked by safety gate", flush=False)
        assert session.report is None
        with pytest.raises(SafetyGateBlockedError):
            session.compile_incomplete_report(flush=False)

        # All 3 verdicts persisted to vpi_safety_audit
        audits = store.list_safety_audits(session.session_id)
        assert [(a.phase, a.verdict, a.rule_id) for a in audits] == [
            ("phase0_intake", SafetyVerdict.ALLOW, "rule-ok"),
            ("formalize_and_verify", SafetyVerdict.WARN, "rule-warn"),
            ("synthesize_and_publish", SafetyVerdict.BLOCK, "rule-block"),
        ]
    finally:
        store.close()


@pytest.mark.unit
def test_safety_gate_exception_fails_closed(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'safety_fail_closed.db'}")
    try:
        gate = _ConfigurableGate(raise_on_phase="phase0_intake")
        session = DeliberationSession(
            problem="Classifier outage test",
            budget_per_agent=6,
            max_generations=1,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
            domain_plugin=_GatedPhysicsPlugin(gate),
        )
        with pytest.raises(SafetyGateBlockedError) as exc_info:
            session.evaluate_safety_gate("phase0_intake", {"problem": "test"})
        assert exc_info.value.rule_id == "gate_error"
        assert session.safety_blocked is True
        assert session.report is None

        audits = store.list_safety_audits(session.session_id)
        assert len(audits) == 1
        assert audits[0].verdict == SafetyVerdict.BLOCK
        assert audits[0].rule_id == "gate_error"
    finally:
        store.close()
