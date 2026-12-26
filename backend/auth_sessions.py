"""Compatibility alias for ``agentic_science_core.auth_sessions``."""

from __future__ import annotations

import sys

from agentic_science_core import auth_sessions as _impl
from agentic_science_core.auth_sessions import *  # noqa: F401, F403

sys.modules[__name__] = _impl
