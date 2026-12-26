"""Compatibility alias for ``agentic_science_core.paper_resolver`` with arXiv resolver registered."""

from __future__ import annotations

import sys

from agentic_science_core import paper_resolver as _impl
from agentic_science_core.paper_resolver import *  # noqa: F401, F403
from vpi_physics.arxiv_resolver import register_arxiv_resolver

register_arxiv_resolver()

sys.modules[__name__] = _impl
