"""Compatibility alias for ``vpi_physics.evals.grader``."""

from __future__ import annotations

import sys

from vpi_physics.evals import grader as _impl
from vpi_physics.evals.grader import *  # noqa: F401, F403

sys.modules[__name__] = _impl
