"""Compatibility alias for ``agentic_science_core.logging_config``."""

from __future__ import annotations

import sys

from agentic_science_core import logging_config as _impl
from agentic_science_core.logging_config import *  # noqa: F401, F403

sys.modules[__name__] = _impl
