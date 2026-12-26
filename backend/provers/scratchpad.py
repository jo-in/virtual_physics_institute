"""Compatibility alias for ``agentic_science_sandbox.scratchpad``."""

from __future__ import annotations

import sys

from agentic_science_sandbox import scratchpad as _impl
from agentic_science_sandbox.scratchpad import *  # noqa: F401, F403

sys.modules[__name__] = _impl
