"""Compatibility alias for ``agentic_science_core.safety``."""

from __future__ import annotations

import sys

from agentic_science_core import safety as _impl
from agentic_science_core.safety import (  # noqa: F401
    NoOpSafetyPolicyGate,
    SafetyAuditRecord,
    SafetyGateBlockedError,
)

sys.modules[__name__] = _impl
