"""Transitional compatibility alias for physics oracle grader (canonical: backend.domains.physics.evals.grader)."""

from __future__ import annotations

import sys

from backend.domains.physics.evals import grader as _impl
from backend.domains.physics.evals.grader import (  # noqa: F401
    ORACLE_WEIGHT,
    build_oracle_script,
    evaluate_criteria,
    grade_submission,
    grade_submission_async,
    has_result_expr_assignment,
    strip_assertions,
)

sys.modules[__name__] = _impl
