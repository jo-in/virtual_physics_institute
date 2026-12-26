"""Compatibility alias for ``vpi_physics.arxiv_resolver``."""

from __future__ import annotations

import sys

from vpi_physics import arxiv_resolver as _impl
from vpi_physics.arxiv_resolver import *  # noqa: F401, F403

sys.modules[__name__] = _impl
