"""Thin VPI-defaulting compatibility wrapper around ``agentic_science_core.evals.runner``."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from agentic_science_core.contracts import DomainPlugin
from agentic_science_core.evals import runner as _core_runner
from agentic_science_core.evals.runner import (
    GraderFn,
    extract_vpi_submission,
    summarize_arm,
)
from agentic_science_core.evals.schemas import EvalArm, EvalCase, EvalReport, EvalRunResult
from agentic_science_core.schemas import LLMConfig
from vpi_physics.evals.arms import (
    PHYSICS_DEFAULT_SWEEP_ARMS as DEFAULT_SWEEP_ARMS,
)
from vpi_physics.evals.arms import (
    PHYSICS_EVAL_ARMS as DEFAULT_ARMS,
)
from vpi_physics.evals.grader import grade_submission_async
from vpi_physics.plugin import PhysicsDomainPlugin
from vpi_physics.verifiers.suite import run_verification_suite_async

DeliberationSession = _core_runner.DeliberationSession


def get_eval_arm(
    name: str,
    *,
    arms: dict[str, EvalArm] | None = None,
) -> EvalArm:
    return _core_runner.get_eval_arm(name, arms=DEFAULT_ARMS if arms is None else arms)


def list_eval_arms(
    names: list[str] | None = None,
    *,
    arms: dict[str, EvalArm] | None = None,
) -> list[EvalArm]:
    if names is None and arms is None:
        return _core_runner.list_eval_arms(list(DEFAULT_SWEEP_ARMS), arms=DEFAULT_ARMS)
    return _core_runner.list_eval_arms(names, arms=DEFAULT_ARMS if arms is None else arms)


async def run_vpi_arm(
    case: EvalCase,
    arm: EvalArm,
    llm_config: LLMConfig,
    *,
    max_usd_budget: float | None = None,
    allow_arxiv: bool = False,
    timeout_seconds: float = 5.0,
    domain_plugin: DomainPlugin | None = None,
    grader: GraderFn | None = None,
) -> EvalRunResult:
    orig_session_cls = _core_runner.DeliberationSession
    if DeliberationSession is not orig_session_cls:
        _core_runner.DeliberationSession = DeliberationSession  # type: ignore[misc]
    try:
        return await _core_runner.run_vpi_arm(
            case=case,
            arm=arm,
            llm_config=llm_config,
            max_usd_budget=max_usd_budget,
            allow_arxiv=allow_arxiv,
            timeout_seconds=timeout_seconds,
            domain_plugin=domain_plugin if domain_plugin is not None else PhysicsDomainPlugin(),
            grader=grader or grade_submission_async,
        )
    finally:
        if _core_runner.DeliberationSession is not orig_session_cls:
            _core_runner.DeliberationSession = orig_session_cls  # type: ignore[misc]


async def run_evaluation(
    cases: list[EvalCase],
    arms: list[EvalArm],
    llm_config: LLMConfig,
    *,
    max_usd_budget: float | None = None,
    allow_arxiv: bool = False,
    timeout_seconds: float = 5.0,
    domain_plugin: DomainPlugin | None = None,
    grader: GraderFn | None = None,
    verifier: Callable[..., Awaitable[Any]] | None = None,
) -> EvalReport:
    plugin = domain_plugin if domain_plugin is not None else PhysicsDomainPlugin()
    return await _core_runner.run_evaluation(
        cases=cases,
        arms=arms,
        llm_config=llm_config,
        max_usd_budget=max_usd_budget,
        allow_arxiv=allow_arxiv,
        timeout_seconds=timeout_seconds,
        domain_plugin=plugin,
        verifier=verifier if verifier is not None else run_verification_suite_async,
        grader=grader or grade_submission_async,
    )


__all__ = [
    "DEFAULT_ARMS",
    "DEFAULT_SWEEP_ARMS",
    "extract_vpi_submission",
    "get_eval_arm",
    "list_eval_arms",
    "run_evaluation",
    "run_vpi_arm",
    "summarize_arm",
]
