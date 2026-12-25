"""Transitional compatibility alias for `backend.domains.physics.verifiers.lean4_prover`."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from backend.domains.physics.verifiers import lean4_prover as _impl

if TYPE_CHECKING:
    from backend.domains.physics.verifiers.lean4_prover import (  # noqa: F401
        _GREEK_TO_ASCII,
        _LEAN_ALLOWED_IMPORT,
        _LEAN_CHEAT_TOKENS,
        _lean_expr_to_sympy,
        _resolve_lean4_binary,
        _strip_lean_comments,
        _transpile_lean4_theorems_to_sympy_kernel,
        run_lean4_verification,
        validate_lean4_code,
    )

sys.modules[__name__] = _impl
