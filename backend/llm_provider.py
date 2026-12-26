"""Compatibility alias for ``agentic_science_core.llm_provider``."""

from __future__ import annotations

import sys

from agentic_science_core import llm_provider as _impl
from agentic_science_core.llm_provider import *  # noqa: F401, F403

sys.modules[__name__] = _impl
