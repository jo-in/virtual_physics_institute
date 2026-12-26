"""Compatibility alias for ``agentic_science_core.app`` defaulting to PhysicsDomainPlugin."""

from __future__ import annotations

import sys

from agentic_science_core import app as _impl
from agentic_science_core.app import *  # noqa: F401, F403
from agentic_science_core.persistence import PersistenceStore
from vpi_physics.plugin import PhysicsDomainPlugin

if _impl.ACTIVE_DOMAIN_PLUGIN is None:
    _physics = PhysicsDomainPlugin()
    _impl.set_persistence_store(PersistenceStore(domain_plugin=_physics))
    _impl.app = _impl.create_app(_physics)

sys.modules[__name__] = _impl
