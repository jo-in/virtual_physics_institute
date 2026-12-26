"""Compatibility alias for ``agentic_science_core.orchestrator.mcts_runner``."""

from __future__ import annotations

import sys

from agentic_science_core.orchestrator import mcts_runner as _impl
from agentic_science_core.orchestrator.mcts_runner import *  # noqa: F401, F403

sys.modules[__name__] = _impl
