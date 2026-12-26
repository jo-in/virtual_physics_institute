"""Compatibility alias for ``vpi_physics.plugin``."""

from __future__ import annotations

import sys

from vpi_physics import plugin as _impl
from vpi_physics.plugin import PHYSICS_RUBRIC_AXES, PHYSICS_ZONES, PhysicsDomainPlugin  # noqa: F401

sys.modules[__name__] = _impl
