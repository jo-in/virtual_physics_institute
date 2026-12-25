"""Transitional compatibility alias for `backend.domains.physics.verifiers.coupling`."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

from backend.domains.physics.verifiers import coupling as _impl

if TYPE_CHECKING:
    from backend.domains.physics.verifiers.coupling import (  # noqa: F401
        VerificationStrength,
        analyze_verification_strength,
        apply_verification_strength,
        extract_code_symbols,
        extract_latex_symbols,
    )

sys.modules[__name__] = _impl
