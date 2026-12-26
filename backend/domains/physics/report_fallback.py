"""Compatibility alias for ``vpi_physics.report_fallback``."""

from __future__ import annotations

import sys

from vpi_physics import report_fallback as _impl
from vpi_physics.report_fallback import *  # noqa: F401, F403

sys.modules[__name__] = _impl
