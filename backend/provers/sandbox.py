"""Compatibility alias for ``agentic_science_sandbox.sandbox``."""

from __future__ import annotations

import sys

from agentic_science_sandbox import sandbox as _impl
from agentic_science_sandbox.sandbox import *  # noqa: F401, F403

sys.modules[__name__] = _impl
