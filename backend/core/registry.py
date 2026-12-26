"""Compatibility alias for ``agentic_science_core.registry``."""

from __future__ import annotations

import sys

from agentic_science_core import registry as _impl
from agentic_science_core.registry import (  # noqa: F401
    DOMAIN_ENTRY_POINT_GROUP,
    PluginNotFoundError,
    list_registered_domains,
    load_domain_plugin,
    register_domain_plugin,
    unregister_domain_plugin,
)

sys.modules[__name__] = _impl
