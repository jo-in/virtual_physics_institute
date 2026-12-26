"""Compatibility alias for ``agentic_science_core.budget``."""

from __future__ import annotations

import sys

from agentic_science_core import budget as _impl
from agentic_science_core.budget import *  # noqa: F401, F403

sys.modules[__name__] = _impl
