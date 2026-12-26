"""Compatibility alias for ``vpi_physics.verifiers.suite``."""

from __future__ import annotations

import sys

from vpi_physics.verifiers import suite as _impl
from vpi_physics.verifiers.suite import *  # noqa: F401, F403

sys.modules[__name__] = _impl
