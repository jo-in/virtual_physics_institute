"""Compatibility alias for ``vpi_physics.constraint_spec``."""

from __future__ import annotations

import sys

from vpi_physics import constraint_spec as _impl
from vpi_physics.constraint_spec import *  # noqa: F401, F403

sys.modules[__name__] = _impl
