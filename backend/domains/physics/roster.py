"""Compatibility alias for ``vpi_physics.roster``."""

from __future__ import annotations

import sys

from vpi_physics import roster as _impl
from vpi_physics.roster import *  # noqa: F401, F403

sys.modules[__name__] = _impl
