"""Compatibility alias for ``vpi_physics.evals.cases``."""

from __future__ import annotations

import sys

from vpi_physics.evals import cases as _impl
from vpi_physics.evals.cases import *  # noqa: F401, F403
from vpi_physics.evals.cases import _oracle_preamble as _oracle_preamble  # noqa: F401

sys.modules[__name__] = _impl
