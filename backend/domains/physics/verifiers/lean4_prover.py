"""Compatibility alias for ``vpi_physics.verifiers.lean4_prover``."""

from __future__ import annotations

import sys

from vpi_physics.verifiers import lean4_prover as _impl
from vpi_physics.verifiers.lean4_prover import *  # noqa: F401, F403

sys.modules[__name__] = _impl
