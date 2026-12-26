"""Compatibility alias for ``agentic_science_sandbox.server``."""

from __future__ import annotations

import sys

from agentic_science_sandbox import server as _impl
from agentic_science_sandbox.server import (  # noqa: F401
    MAX_BODY_BYTES,
    MAX_CODE_CHARS,
    VerifyRequestBody,
    create_app,
    create_health_app,
    serve,
)

sys.modules[__name__] = _impl
