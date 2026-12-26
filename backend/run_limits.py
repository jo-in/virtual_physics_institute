"""Compatibility alias for ``agentic_science_core.run_limits``."""

from __future__ import annotations

import sys

from agentic_science_core import run_limits as _impl
from agentic_science_core.run_limits import *  # noqa: F401, F403

sys.modules[__name__] = _impl
