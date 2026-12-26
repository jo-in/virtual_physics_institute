"""Compatibility alias for ``agentic_science_sandbox.registry``."""

from __future__ import annotations

import sys

from agentic_science_sandbox import registry as _impl
from agentic_science_sandbox.registry import (  # noqa: F401
    SANDBOX_VERIFIER_ENTRY_POINT_GROUP,
    NativeRequestDetector,
    SandboxVerifierEntry,
    SandboxVerifierRegistry,
    ToolchainProbe,
    VerifierHandler,
    WarmupHook,
    get_default_registry,
    reset_default_registry,
)

sys.modules[__name__] = _impl
