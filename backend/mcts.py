"""Compatibility alias for ``agentic_science_core.mcts``."""

from __future__ import annotations

import sys

from agentic_science_core import mcts as _impl
from agentic_science_core.mcts import *  # noqa: F401, F403

sys.modules[__name__] = _impl
