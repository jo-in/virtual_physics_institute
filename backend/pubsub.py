"""Compatibility alias for ``agentic_science_core.pubsub``."""

from __future__ import annotations

import sys

from agentic_science_core import pubsub as _impl
from agentic_science_core.pubsub import *  # noqa: F401, F403

sys.modules[__name__] = _impl
