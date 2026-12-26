"""Domain-agnostic evaluation and ablation harness for Agentic Science Core."""

from __future__ import annotations

from .baseline import run_single_model_baseline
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
    "EvalArm",
    "EvalCase",
    "EvalCriterion",
    "EvalReport",
    "EvalRunResult",
    "EvalSubmission",
    "GradeOutcome",
    "extract_vpi_submission",
    "get_eval_arm",
    "list_eval_arms",
    "render_markdown_report",
    "run_evaluation",
    "run_single_model_baseline",
    "run_vpi_arm",
    "summarize_arm",
    "write_eval_artifacts",
]
