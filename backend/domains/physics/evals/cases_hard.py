"""Compatibility alias for ``vpi_physics.evals.cases_hard``."""

from __future__ import annotations

import sys

from vpi_physics.evals import cases_hard as _impl
from vpi_physics.evals.cases_hard import *  # noqa: F401, F403

sys.modules[__name__] = _impl
