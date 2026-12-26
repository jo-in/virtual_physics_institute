"""Compatibility alias for ``vpi_physics.latex_extractor``."""

from __future__ import annotations

import sys

from vpi_physics import latex_extractor as _impl
from vpi_physics.latex_extractor import *  # noqa: F401, F403

sys.modules[__name__] = _impl
