"""Compatibility alias for ``agentic_science_core.orchestrator.report_fallback``."""

from __future__ import annotations

import sys

from agentic_science_core.orchestrator import report_fallback as _impl
from agentic_science_core.orchestrator.report_fallback import *  # noqa: F401, F403

sys.modules[__name__] = _impl
