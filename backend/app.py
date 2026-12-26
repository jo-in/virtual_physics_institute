"""Compatibility alias for ``agentic_science_core.app`` defaulting to PhysicsDomainPlugin."""

from __future__ import annotations

import os
import sys

# Default to the physics plugin before importing Core so module-level STORE initialization
# opens a single vpi_* store instead of creating a throwaway asc_* store first.
os.environ.setdefault("ASC_DOMAIN", "physics")

from agentic_science_core import app as _impl  # noqa: E402
from agentic_science_core.app import *  # noqa: E402, F401, F403
from agentic_science_core.persistence import PersistenceStore  # noqa: E402
from vpi_physics.plugin import PhysicsDomainPlugin  # noqa: E402

if _impl.ACTIVE_DOMAIN_PLUGIN is None:
    _prev_store = _impl.STORE
    _physics = PhysicsDomainPlugin()
    _impl.set_persistence_store(PersistenceStore(domain_plugin=_physics))
    _prev_store.close()
    _impl.app = _impl.create_app(_physics)

sys.modules[__name__] = _impl
