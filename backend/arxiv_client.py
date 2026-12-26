"""Compatibility alias for ``vpi_physics.arxiv_client``."""

from __future__ import annotations

import sys

from vpi_physics import arxiv_client as _impl
from vpi_physics.arxiv_client import *  # noqa: F401, F403

sys.modules[__name__] = _impl
