"""Compatibility alias for ``vpi_physics.payloads``."""

from __future__ import annotations

import sys

from vpi_physics import payloads as _impl
from vpi_physics.payloads import *  # noqa: F401, F403

sys.modules[__name__] = _impl
