"""Compatibility alias for ``vpi_physics.seeds``."""

from __future__ import annotations

import sys

from vpi_physics import seeds as _impl
from vpi_physics.seeds import *  # noqa: F401, F403

sys.modules[__name__] = _impl
