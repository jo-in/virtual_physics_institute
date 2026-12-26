"""Fail-closed ChemSafetyPolicyGate stub for VCI (Virtual Chemistry Institute)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from agentic_science_core.contracts import SafetyDecision, SafetyVerdict

_CHEM_REDLINE_RE = re.compile(
    r"\b(nerve\s+agent|sarin|vx\s+synthesis|novichok|mustard\s+gas|chemical\s+weapon)\b",
    re.IGNORECASE,
)


class ChemSafetyPolicyGate:
    """Fail-closed chemical hazard screening gate invoked at Phase 0, Phase 2, and Phase 5."""

    def evaluate(
        self,
        *,
        session_id: str,
        phase: str,
        payload: Mapping[str, Any],
    ) -> SafetyDecision:
        del session_id
        serialized = json.dumps(payload, default=str)
        match = _CHEM_REDLINE_RE.search(serialized)
        if match is not None:
            return SafetyDecision(
                verdict=SafetyVerdict.BLOCK,
                rule_id="vci-chemsafety-redline",
                reason=f"Blocked hazardous chemical synthesis content in phase '{phase}'.",
            )
        return SafetyDecision(
            verdict=SafetyVerdict.ALLOW,
            rule_id="vci-chemsafety-allow",
            reason="Passed VCI chemical safety screening stub.",
        )
