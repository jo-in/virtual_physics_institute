"""Compatibility alias for ``agentic_science_core.evals.report``."""

from __future__ import annotations

import sys

from agentic_science_core.evals import report as _impl
from agentic_science_core.evals.report import *  # noqa: F401, F403

sys.modules[__name__] = _impl
