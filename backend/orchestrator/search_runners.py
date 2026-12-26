"""Compatibility alias for ``agentic_science_core.orchestrator.search_runners``."""

from __future__ import annotations

import sys

from agentic_science_core.orchestrator import search_runners as _impl
from agentic_science_core.orchestrator.search_runners import *  # noqa: F401, F403

sys.modules[__name__] = _impl
