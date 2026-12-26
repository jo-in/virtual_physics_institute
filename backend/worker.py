"""Compatibility shim for ``agentic_science_core.worker`` (supports ``python -m backend.worker``)."""

from __future__ import annotations

import asyncio
import os
import sys

from agentic_science_core import worker as _impl
from agentic_science_core.worker import *  # noqa: F401, F403

if __name__ != "__main__":
    sys.modules[__name__] = _impl
else:  # pragma: no cover - CLI entrypoint
    os.environ.setdefault("ASC_DOMAIN", "physics")
    asyncio.run(_impl._run_cli_worker())
