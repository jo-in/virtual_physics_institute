"""Core SafetyPolicyGate primitives: NoOp pass-through, blocking error, and audit records."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from .contracts import SafetyDecision, SafetyVerdict


class SafetyGateBlockedError(RuntimeError):
    """Raised when a domain SafetyPolicyGate blocks execution or fails closed."""

    def __init__(
        self,
        decision: SafetyDecision,
        *,
        session_id: str,
        phase: str,
    ) -> None:
        self.decision = decision
        self.session_id = session_id
        self.phase = phase
        self.rule_id = decision.rule_id
        self.reason = decision.reason
        msg = (
            f"Safety gate blocked session {session_id} in phase {phase}"
            f" (rule={decision.rule_id or 'unspecified'}): {decision.reason or 'blocked'}"
        )
        super().__init__(msg)


class SafetyAuditRecord(BaseModel):
    """Persisted audit record for every SafetyPolicyGate evaluation."""

    session_id: str
    phase: str
    verdict: SafetyVerdict
    rule_id: str = ""
    reason: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class NoOpSafetyPolicyGate:
    """Default pass-through SafetyPolicyGate for domains without bio/chem hazard gates."""

    def evaluate(
        self,
        *,
        session_id: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        del session_id, phase, payload
        return SafetyDecision(
            verdict=SafetyVerdict.ALLOW,
            rule_id="noop",
            reason="No safety restrictions configured for domain.",
        )
