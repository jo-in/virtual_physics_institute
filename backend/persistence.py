"""Compatibility alias for ``agentic_science_core.persistence``."""

from __future__ import annotations

import sys

from agentic_science_core import persistence as _impl
from agentic_science_core.persistence import *  # noqa: F401, F403

sys.modules[__name__] = _impl
