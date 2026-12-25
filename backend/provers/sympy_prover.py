"""Transitional compatibility alias for `backend.domains.physics.verifiers.sympy_prover`."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from backend.domains.physics.verifiers import sympy_prover as _impl

if TYPE_CHECKING:
    from backend.domains.physics.verifiers.sympy_prover import (  # noqa: F401
        run_sympy_check,
        run_sympy_verification,
    )

sys.modules[__name__] = _impl
