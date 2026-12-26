"""Compatibility alias for ``vpi_physics.verifiers.cadabra_prover``."""

from __future__ import annotations

import sys

from vpi_physics.verifiers import cadabra_prover as _impl
from vpi_physics.verifiers.cadabra_prover import *  # noqa: F401, F403

sys.modules[__name__] = _impl
