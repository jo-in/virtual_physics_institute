"""Compatibility alias for ``agentic_science_core.security``."""

from __future__ import annotations

import sys

from agentic_science_core import security as _impl
from agentic_science_core.security import *  # noqa: F401, F403

sys.modules[__name__] = _impl
