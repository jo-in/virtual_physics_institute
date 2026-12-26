"""Thin VPI-defaulting compatibility wrapper around ``agentic_science_core.evals.baseline``."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from agentic_science_core.evals import baseline as _core_baseline
from agentic_science_core.evals.schemas import EvalArm, EvalCase, EvalRunResult
from agentic_science_core.schemas import LLMConfig, VerificationArtifact
from vpi_physics.evals.grader import grade_submission_async
from vpi_physics.verifiers.coupling import apply_verification_strength
from vpi_physics.verifiers.suite import run_verification_suite_async

_BASELINE_SYSTEM_PROMPT = _core_baseline._BASELINE_SYSTEM_PROMPT
_candidate_rank = _core_baseline._candidate_rank


async def run_single_model_baseline(
    case: EvalCase,
    arm: EvalArm,
    llm_config: LLMConfig,
    *,
    max_usd_budget: float | None = None,
    timeout_seconds: float = 5.0,
    system_prompt: str | None = None,
    verifier: Callable[..., Awaitable[VerificationArtifact]] | None = None,
    grader: Callable[..., Awaitable[Any]] | None = None,
    strength_checker: Callable[[VerificationArtifact, str], VerificationArtifact] | None = None,
) -> EvalRunResult:
    """Run a single-model baseline with VPI's physics verifier, oracle grader, and coupling checker."""
    return await _core_baseline.run_single_model_baseline(
        case=case,
        arm=arm,
        llm_config=llm_config,
        max_usd_budget=max_usd_budget,
        timeout_seconds=timeout_seconds,
        system_prompt=system_prompt,
        verifier=verifier or run_verification_suite_async,
        grader=grader or grade_submission_async,
        strength_checker=strength_checker or apply_verification_strength,
    )
