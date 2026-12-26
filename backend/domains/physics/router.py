"""Compatibility alias for ``vpi_physics.router``."""

from __future__ import annotations

import sys

from vpi_physics import router as _impl
from vpi_physics.router import *  # noqa: F401, F403

sys.modules[__name__] = _impl
