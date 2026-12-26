"""Compatibility alias for ``vpi_physics.lemma_graph``."""

from __future__ import annotations

import sys

from vpi_physics import lemma_graph as _impl
from vpi_physics.lemma_graph import *  # noqa: F401, F403

sys.modules[__name__] = _impl
