"""Compatibility alias for ``agentic_science_core.orchestrator.prompts``."""

from __future__ import annotations

import sys

from agentic_science_core.orchestrator import prompts as _impl
from agentic_science_core.orchestrator.prompts import *  # noqa: F401, F403

sys.modules[__name__] = _impl
