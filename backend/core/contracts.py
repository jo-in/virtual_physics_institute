"""Compatibility alias for ``agentic_science_core.contracts``."""

from __future__ import annotations

import sys

from agentic_science_core import contracts as _impl
from agentic_science_core.contracts import (  # noqa: F401
    DomainManifest,
    DomainPlugin,
    EvidenceDAGProtocol,
    RubricAxisSpec,
    SafetyDecision,
    SafetyPolicyGate,
    SafetyVerdict,
    SandboxProfile,
    VerificationPipeline,
    ZoneSpec,
)

sys.modules[__name__] = _impl
