"""Compatibility alias for ``agentic_science_core.evals.schemas``."""

from __future__ import annotations

import sys

import agentic_science_core.evals.schemas as _impl
from agentic_science_core.evals.schemas import *  # noqa: F401, F403

sys.modules[__name__] = _impl
