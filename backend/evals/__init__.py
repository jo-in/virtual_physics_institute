"""Evaluation and ablation harness for Virtual Physics Institute."""

from .baseline import run_single_model_baseline
from .cases import EVAL_CASES, HARD_EVAL_CASES, VALID_TIER_FILTERS, get_eval_case, list_eval_cases
from .grader import (
    build_oracle_script,
    evaluate_criteria,
    grade_submission,
    grade_submission_async,
    has_result_expr_assignment,
    strip_assertions,
)
from .report import render_markdown_report, write_eval_artifacts
from .runner import (
    DEFAULT_ARMS,
    DEFAULT_SWEEP_ARMS,
    extract_vpi_submission,
    get_eval_arm,
    list_eval_arms,
    run_evaluation,
    run_vpi_arm,
    summarize_arm,
)
from .schemas import (
    ArmSummary,
    CriterionResult,
    EvalArm,
    EvalCase,
    EvalCriterion,
    EvalReport,
    EvalRunResult,
    EvalSubmission,
    GradeOutcome,
)

__all__ = [
    "ArmSummary",
    "CriterionResult",
    "DEFAULT_ARMS",
    "DEFAULT_SWEEP_ARMS",
    "EVAL_CASES",
    "HARD_EVAL_CASES",
    "VALID_TIER_FILTERS",
    "EvalArm",
    "EvalCase",
    "EvalCriterion",
    "EvalReport",
    "EvalRunResult",
    "EvalSubmission",
    "GradeOutcome",
    "build_oracle_script",
    "evaluate_criteria",
    "extract_vpi_submission",
    "get_eval_arm",
    "get_eval_case",
    "grade_submission",
    "grade_submission_async",
    "has_result_expr_assignment",
    "list_eval_arms",
    "list_eval_cases",
    "render_markdown_report",
    "run_evaluation",
    "run_single_model_baseline",
    "run_vpi_arm",
    "strip_assertions",
    "summarize_arm",
    "write_eval_artifacts",
]
