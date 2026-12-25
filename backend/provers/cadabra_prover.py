"""Transitional compatibility alias for `backend.domains.physics.verifiers.cadabra_prover`."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from backend.domains.physics.verifiers import cadabra_prover as _impl

if TYPE_CHECKING:
    from backend.domains.physics.verifiers.cadabra_prover import (  # noqa: F401
        _BRIDGE_ONLY_DIRECTIVES,
        _FORBIDDEN_CDB_PATTERNS,
        _clean_idx_name,
        _parse_tensor_atom,
        _parse_tensor_poly,
        _resolve_cadabra_binary,
        _strip_cadabra_comments_and_strings,
        _transpile_cadabra_to_python,
        run_cadabra_verification,
        validate_cadabra_code,
    )

sys.modules[__name__] = _impl
