"""Compatibility alias for ``agentic_science_core.payloads``."""

from __future__ import annotations

import sys

from agentic_science_core import payloads as _impl
from agentic_science_core.payloads import *  # noqa: F401, F403

sys.modules[__name__] = _impl
