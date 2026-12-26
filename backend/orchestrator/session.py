"""Compatibility alias for ``agentic_science_core.orchestrator.session``."""

from __future__ import annotations

import sys

from agentic_science_core.orchestrator import session as _impl
from agentic_science_core.orchestrator.session import *  # noqa: F401, F403

sys.modules[__name__] = _impl
