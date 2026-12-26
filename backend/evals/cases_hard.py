"""Transitional compatibility alias for hard physics eval cases (canonical: backend.domains.physics.evals.cases_hard)."""

from __future__ import annotations

import sys

from backend.domains.physics.evals import cases_hard as _impl
from backend.domains.physics.evals.cases_hard import HARD_EVAL_CASES  # noqa: F401

sys.modules[__name__] = _impl
