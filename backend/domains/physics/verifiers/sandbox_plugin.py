"""Compatibility alias for ``vpi_physics.verifiers.sandbox_plugin``."""

from __future__ import annotations

import sys

from vpi_physics.verifiers import sandbox_plugin as _impl
from vpi_physics.verifiers.sandbox_plugin import *  # noqa: F401, F403

sys.modules[__name__] = _impl
