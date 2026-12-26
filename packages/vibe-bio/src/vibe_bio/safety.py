"""Fail-closed BiosafetyPolicyGate stub for VIBE (Virtual Institute of Bio Engineering)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from agentic_science_core.contracts import SafetyDecision, SafetyVerdict

_BIO_REDLINE_RE = re.compile(
    r"\b(bioweapon|smallpox|variola|ebola\s+rescue|gain[- ]of[- ]function\s+pandemic|ricin\s+synthesis)\b",
    re.IGNORECASE,
)


class BiosafetyPolicyGate:
    """Fail-closed biosecurity screening gate invoked at Phase 0, Phase 2, and Phase 5."""

    def evaluate(
        self,
        *,
        session_id: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        del session_id
        serialized = json.dumps(payload, default=str)
        match = _BIO_REDLINE_RE.search(serialized)
        if match is not None:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vibe-biosafety-redline",
                reason=f"Blocked high-risk biosecurity content in phase '{phase}'.",
            )
        return SafetyDecision(
            verdict=SafetyVerdict.ALLOW,
            rule_id="vibe-biosafety-allow",
            reason="Passed VIBE biosafety screening stub.",
        )
