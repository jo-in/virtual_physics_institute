"""Compatibility alias for ``agentic_science_core.oidc``."""

from __future__ import annotations

import sys

from agentic_science_core import oidc as _impl
from agentic_science_core.oidc import *  # noqa: F401, F403

sys.modules[__name__] = _impl
