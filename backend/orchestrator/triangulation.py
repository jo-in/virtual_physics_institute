"""Compatibility alias for ``vpi_physics.triangulation``."""

from __future__ import annotations

import sys

from vpi_physics import triangulation as _impl
from vpi_physics.triangulation import *  # noqa: F401, F403

sys.modules[__name__] = _impl
