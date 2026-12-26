"""Transitional compatibility alias for physics eval cases (canonical: backend.domains.physics.evals.cases)."""

from __future__ import annotations

import sys

from backend.domains.physics.evals import cases as _impl
from backend.domains.physics.evals.cases import (  # noqa: F401
    EVAL_CASES,
    HARD_EVAL_CASES,
    VALID_TIER_FILTERS,
    _oracle_preamble,
    get_eval_case,
    list_eval_cases,
)

sys.modules[__name__] = _impl
