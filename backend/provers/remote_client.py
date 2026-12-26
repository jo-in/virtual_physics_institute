"""Compatibility alias for ``agentic_science_core.remote_client``."""

from __future__ import annotations

import sys

from agentic_science_core import remote_client as _impl
from agentic_science_core.remote_client import *  # noqa: F401, F403

sys.modules[__name__] = _impl
