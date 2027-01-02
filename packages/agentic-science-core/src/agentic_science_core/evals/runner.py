"""Ablation and evaluation runner comparing single-model baselines against VPI configurations."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from ..contracts import DomainPlugin
from ..orchestrator import DeliberationSession
from ..schemas import ArxivPaper, LLMConfig, Proposal
from .baseline import run_single_model_baseline
from .schemas import (
    ArmSummary,
    EvalArm,
    EvalCase,
    EvalReport,
    EvalRunResult,
    EvalSubmission,
    GradeOutcome,
)

DEFAULT_ARMS: dict[str, EvalArm] = {
    "baseline_single": EvalArm(
        name="baseline_single",
        description="Single-model 1-shot baseline (no repair loop).",
        mode="baseline",
        search_mode="standard",
        decorrelation_preset="uniform",
        max_repair_retries=0,
    ),
    "baseline_retry": EvalArm(
        name="baseline_retry",
        description="Single-model verify-and-repair baseline (up to 2 self-repair retries).",
        mode="baseline",
        search_mode="standard",
        decorrelation_preset="uniform",
        max_repair_retries=2,
    ),
    "vpi_standard": EvalArm(
        name="vpi_standard",
        description="Full 5-phase deliberation with linear multi-generation search.",
        mode="vpi",
        search_mode="standard",
        decorrelation_preset="uniform",
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
    ),
    "vpi_mcts": EvalArm(
        name="vpi_mcts",
        description="Full 5-phase deliberation with UCT MCTS search.",
        mode="vpi",
        search_mode="mcts",
        decorrelation_preset="uniform",
        mcts_rollouts=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
        max_scratchpad_turns=3,
    ),
    "vpi_beam": EvalArm(
        name="vpi_beam",
        description="Full 5-phase deliberation with Verifier-Guided Beam Search.",
        mode="vpi",
        search_mode="beam_search",
        decorrelation_preset="uniform",
        beam_width=2,
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
    ),
    "vpi_halving": EvalArm(
        name="vpi_halving",
        description="Full 5-phase deliberation with Sequential Halving.",
        mode="vpi",
        search_mode="sequential_halving",
        decorrelation_preset="uniform",
        max_generations=1,
        budget_per_agent=12,
        max_repair_retries=2,
    ),
}
DEFAULT_SWEEP_ARMS: tuple[str, ...] = (
    "baseline_single",
    "vpi_standard",
    "vpi_mcts",
    "vpi_beam",
    "vpi_halving",
)

GraderFn = Callable[..., Awaitable[GradeOutcome]]


async def _default_noop_grader(
    case: EvalCase,
    submission: EvalSubmission,
    *,
    timeout_seconds: float = 5.0,
) -> GradeOutcome:
    del case, submission, timeout_seconds
    return GradeOutcome(
        ground_truth_passed=False,
        symbolic_oracle_status="SKIPPED",
        symbolic_oracle_detail="No domain grader supplied.",
        criteria_score=0.0,
        criterion_results=[],
    )


def get_eval_arm(
    name: str,
    *,
    arms: dict[str, EvalArm] | None = None,
) -> EvalArm:
    """Return a copy of an EvalArm by name, or raise KeyError."""
    registry = arms if arms is not None else DEFAULT_ARMS
    if name not in registry:
        valid = ", ".join(sorted(registry))
        raise KeyError(f"Unknown eval arm '{name}'. Available arms: {valid}")
    return registry[name].model_copy(deep=True)


def list_eval_arms(
    names: list[str] | None = None,
    *,
    arms: dict[str, EvalArm] | None = None,
) -> list[EvalArm]:
    """Return requested EvalArms in order (or DEFAULT_SWEEP_ARMS when `names` is None)."""
    registry = arms if arms is not None else DEFAULT_ARMS
    default_names = tuple(registry.keys()) if arms is not None else DEFAULT_SWEEP_ARMS
    selected = list(dict.fromkeys(default_names if names is None else names))
    return [get_eval_arm(n, arms=registry) for n in selected]


async def _empty_arxiv_fetcher(_problem: str, _max_results: int) -> list[ArxivPaper]:
    return []


def _select_winning_proposal(session: DeliberationSession) -> Proposal | None:
    if session.winning_proposal_id:
        for prop in session.proposals:
            if prop.proposal_id == session.winning_proposal_id:
                return prop
    active = [p for p in session.proposals if not p.pruned]
    candidates = active or session.proposals
    if not candidates:
        return None
    return max(candidates, key=lambda p: (p.verification.status == "VERIFIED", p.average_score))


def extract_vpi_submission(
    session: DeliberationSession,
) -> tuple[EvalSubmission, bool, str, float, str]:
    """Extract normalized EvalSubmission, internal_verified flag, winner ID, rubric score, and trust_level."""
    winner = _select_winning_proposal(session)
    report_md = session.report.to_combined_markdown() if session.report is not None else ""

    if winner is None:
        return EvalSubmission(report_markdown=report_md), False, "", 0.0, "UNVERIFIED"

    sympy_code = winner.verification.code
    internal_verified = winner.verification.status == "VERIFIED"
    trust_level = winner.verification.trust_level
    if session.report is not None and session.report.final_verification_subject in (
        winner.proposal_id,
        f"proposal:{winner.proposal_id}",
    ):
        if session.report.final_verification.code:
            sympy_code = session.report.final_verification.code
        internal_verified = session.report.final_verification.status == "VERIFIED"
        trust_level = session.report.final_verification.trust_level

    steps_text = "\n".join(f"{s.statement} {s.latex}" for s in winner.steps)
    submission = EvalSubmission(
        title=winner.title,
        core_ansatz_latex=winner.core_ansatz_latex,
        sympy_code=sympy_code,
        steps_text=steps_text,
        limiting_cases=list(winner.limiting_cases),
        falsifiable_prediction=winner.falsifiable_prediction,
        report_markdown=report_md,
    )
    return submission, internal_verified, winner.proposal_id, float(winner.average_score), trust_level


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
    """Execute one full DeliberationSession on `case` under `arm` and grade independently."""
    t0 = time.perf_counter()
    session = DeliberationSession(
        problem=case.full_problem_prompt(),
        scenario_key=f"eval_{case.case_id}",
        budget_per_agent=arm.budget_per_agent,
        max_generations=arm.max_generations,
        search_mode=arm.search_mode,
        mcts_rollouts=arm.mcts_rollouts,
        beam_width=arm.beam_width,
        llm_config=llm_config,
        decorrelation_preset=arm.decorrelation_preset,
        agent_llm_overrides=arm.agent_llm_overrides or None,
        pace_seconds=0.0,
        max_repair_retries=arm.max_repair_retries,
        max_scratchpad_turns=arm.max_scratchpad_turns,
        budget_policy=arm.budget_policy,
        enable_phase0_spec=arm.enable_phase0_spec,
        enable_triangulation=arm.enable_triangulation,
        derivation_mode=arm.derivation_mode,
        skip_ste100=arm.skip_ste100,
        store=None,
        persist_initial=False,
        max_usd_budget=max_usd_budget,
        arxiv_fetcher=(None if allow_arxiv else _empty_arxiv_fetcher),
        verification_timeout_seconds=timeout_seconds,
        domain_plugin=domain_plugin,
    )

    is_live = session.llm.is_live_provider
    eff_model = llm_config.effective_model()
    grade_fn = grader or getattr(session.plugin, "grade_eval_submission_async", None) or _default_noop_grader

    try:
        await session.run_all()
        fallback_count = sum(1 for ev in session.events if ev.event_type == "llm_fallback")
        submission, internal_verified, winner_id, winner_score, trust_level = extract_vpi_submission(
            session
        )
        outcome = await grade_fn(
            case,
            submission,
            timeout_seconds=timeout_seconds,
        )
        false_positive = internal_verified and not outcome.ground_truth_passed
        cost = session.budget.cost_summary()

        return EvalRunResult(
            case_id=case.case_id,
            arm_name=arm.name,
            mode=arm.mode,
            search_mode=arm.search_mode,
            decorrelation_preset=arm.decorrelation_preset,
            provider=llm_config.provider,
            model=eff_model,
            is_live_run=is_live,
            status="COMPLETED",
            ground_truth_passed=outcome.ground_truth_passed,
            symbolic_oracle_status=outcome.symbolic_oracle_status,
            symbolic_oracle_detail=outcome.symbolic_oracle_detail,
            criteria_score=outcome.criteria_score,
            criterion_results=outcome.criterion_results,
            internal_verified=internal_verified,
            verification_trust_level=trust_level,
            false_positive=false_positive,
            winning_proposal_id=winner_id,
            winning_rubric_score=winner_score,
            fallback_count=fallback_count,
            total_calls=session.budget.total_calls_used,
            prompt_tokens=int(cost["prompt_tokens"]),
            completion_tokens=int(cost["completion_tokens"]),
            estimated_cost_usd=float(cost["estimated_cost_usd"]),
            duration_seconds=round(time.perf_counter() - t0, 3),
            extracted_ansatz=submission.core_ansatz_latex,
        )
    except Exception as exc:  # noqa: BLE001
        fallback_count = sum(1 for ev in session.events if ev.event_type == "llm_fallback")
        cost = session.budget.cost_summary()
        return EvalRunResult(
            case_id=case.case_id,
            arm_name=arm.name,
            mode=arm.mode,
            search_mode=arm.search_mode,
            decorrelation_preset=arm.decorrelation_preset,
            provider=llm_config.provider,
            model=eff_model,
            is_live_run=is_live,
            status="FAILED",
            error=f"{type(exc).__name__}: {exc}",
            fallback_count=fallback_count,
            total_calls=session.budget.total_calls_used,
            prompt_tokens=int(cost["prompt_tokens"]),
            completion_tokens=int(cost["completion_tokens"]),
            estimated_cost_usd=float(cost["estimated_cost_usd"]),
            duration_seconds=round(time.perf_counter() - t0, 3),
        )


def summarize_arm(arm: EvalArm, runs: list[EvalRunResult]) -> ArmSummary:
    """Aggregate per-case results for one arm into accuracy, false-positive, and cost metrics."""
    n = len(runs)
    completed = sum(1 for r in runs if r.status == "COMPLETED")
    failed = n - completed
    gt_pass = sum(1 for r in runs if r.ground_truth_passed)
    oracle_pass = sum(1 for r in runs if r.symbolic_oracle_status == "PASSED")
    internal_ver = sum(1 for r in runs if r.internal_verified)
    fp_count = sum(1 for r in runs if r.false_positive)
    total_fallbacks = sum(r.fallback_count for r in runs)
    total_calls = sum(r.total_calls for r in runs)
    total_tokens = sum(r.prompt_tokens + r.completion_tokens for r in runs)
    total_cost = round(sum(r.estimated_cost_usd for r in runs), 6)
    total_duration = sum(r.duration_seconds for r in runs)

    gt_rate = round(gt_pass / n, 4) if n else 0.0
    oracle_rate = round(oracle_pass / n, 4) if n else 0.0
    internal_rate = round(internal_ver / n, 4) if n else 0.0
    fp_rate = round(fp_count / n, 4) if n else 0.0
    gap = round(internal_rate - gt_rate, 4)
    mean_score = round(sum(r.criteria_score for r in runs) / n, 4) if n else 0.0
    mean_calls = round(total_calls / n, 2) if n else 0.0
    mean_cost = round(total_cost / n, 6) if n else 0.0
    mean_dur = round(total_duration / n, 3) if n else 0.0

    passes_per_usd = round(gt_pass / total_cost, 4) if total_cost > 0 else None
    pass_rate_per_usd = round(gt_rate / total_cost, 4) if total_cost > 0 else None

    return ArmSummary(
        arm_name=arm.name,
        mode=arm.mode,
        search_mode=("single_model" if arm.mode == "baseline" else arm.search_mode),
        decorrelation_preset=arm.decorrelation_preset,
        cases_total=n,
        cases_completed=completed,
        cases_failed=failed,
        ground_truth_pass_count=gt_pass,
        ground_truth_pass_rate=gt_rate,
        symbolic_oracle_pass_rate=oracle_rate,
        internal_verified_count=internal_ver,
        internal_verified_rate=internal_rate,
        false_positive_count=fp_count,
        false_positive_rate=fp_rate,
        unverified_oracle_gap=gap,
        mean_criteria_score=mean_score,
        total_fallbacks=total_fallbacks,
        mean_calls=mean_calls,
        total_tokens=total_tokens,
        total_cost_usd=total_cost,
        mean_cost_usd=mean_cost,
        mean_duration_seconds=mean_dur,
        passes_per_usd=passes_per_usd,
        pass_rate_per_usd=pass_rate_per_usd,
    )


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
    strength_checker: Callable[..., Any] | None = None,
) -> EvalReport:
    """Execute all (case, arm) pairs sequentially and return a complete EvalReport."""
    runs: list[EvalRunResult] = []
    runs_by_arm: dict[str, list[EvalRunResult]] = {arm.name: [] for arm in arms}
    effective_verifier = (
        verifier
        if verifier is not None
        else (getattr(domain_plugin, "verify_proposal", None) if domain_plugin is not None else None)
    )
    effective_strength_checker = (
        strength_checker
        if strength_checker is not None
        else (
            getattr(domain_plugin, "apply_verification_strength", None)
            if domain_plugin is not None
            else None
        )
    )

    for arm in arms:
        for case in cases:
            if arm.mode == "baseline":
                result = await run_single_model_baseline(
                    case=case,
                    arm=arm,
                    llm_config=llm_config,
                    max_usd_budget=max_usd_budget,
                    timeout_seconds=timeout_seconds,
                    grader=grader,
                    verifier=effective_verifier,
                    strength_checker=effective_strength_checker,
                )
            else:
                result = await run_vpi_arm(
                    case=case,
                    arm=arm,
                    llm_config=llm_config,
                    max_usd_budget=max_usd_budget,
                    allow_arxiv=allow_arxiv,
                    timeout_seconds=timeout_seconds,
                    domain_plugin=domain_plugin,
                    grader=grader,
                )
            runs.append(result)
            runs_by_arm[arm.name].append(result)

    summaries = [summarize_arm(arm, runs_by_arm[arm.name]) for arm in arms]
    is_live_run = any(r.is_live_run for r in runs) if runs else (llm_config.provider != "benchmark")

    return EvalReport(
        is_live_run=is_live_run,
        provider=llm_config.provider,
        model=llm_config.effective_model(),
        allow_arxiv=allow_arxiv,
        case_ids=[c.case_id for c in cases],
        arm_names=[a.name for a in arms],
        arm_summaries=summaries,
        runs=runs,
    )
