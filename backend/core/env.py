"""Compatibility alias for ``agentic_science_sandbox.env``."""

from __future__ import annotations

import sys

from agentic_science_sandbox import env as _impl
from agentic_science_sandbox.env import ENV_PREFIXES, env_names, get_env, pop_env  # noqa: F401

sys.modules[__name__] = _impl
