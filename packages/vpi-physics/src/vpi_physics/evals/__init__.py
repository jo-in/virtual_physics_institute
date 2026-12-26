"""Physics-domain evaluation arms, benchmark cases, and SymPy oracle grader."""

from __future__ import annotations

from .arms import PHYSICS_DEFAULT_SWEEP_ARMS, PHYSICS_EVAL_ARMS
from .cases import EVAL_CASES, get_eval_case, list_eval_cases
from .cases_hard import HARD_EVAL_CASES
from .grader import grade_submission, grade_submission_async

__all__ = [
    "EVAL_CASES",
    "HARD_EVAL_CASES",
    "PHYSICS_DEFAULT_SWEEP_ARMS",
    "PHYSICS_EVAL_ARMS",
    "get_eval_case",
    "grade_submission",
    "grade_submission_async",
    "list_eval_cases",
]
