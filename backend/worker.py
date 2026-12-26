"""Compatibility alias for ``agentic_science_core.worker``."""

from __future__ import annotations

import sys

from agentic_science_core import worker as _impl
from agentic_science_core.worker import *  # noqa: F401, F403

sys.modules[__name__] = _impl
