"""Compatibility alias for ``agentic_science_core.orchestrator.roles``."""

from __future__ import annotations

import sys

from agentic_science_core.orchestrator import roles as _impl
from agentic_science_core.orchestrator.roles import *  # noqa: F401, F403

sys.modules[__name__] = _impl
