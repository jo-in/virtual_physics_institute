"""Compatibility alias for ``vpi_physics.scoring``."""

from __future__ import annotations

import sys

from vpi_physics import scoring as _impl
from vpi_physics.scoring import *  # noqa: F401, F403

sys.modules[__name__] = _impl
