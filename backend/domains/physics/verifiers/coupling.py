"""Compatibility alias for ``vpi_physics.verifiers.coupling``."""

from __future__ import annotations

import sys

from vpi_physics.verifiers import coupling as _impl
from vpi_physics.verifiers.coupling import *  # noqa: F401, F403

sys.modules[__name__] = _impl
