"""Single-model baseline runner (1-shot and verify-repair) for apples-to-apples VPI comparison."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from ..budget import BudgetGuard, QuotaExhaustedError
from ..llm_provider import (
    PROPOSAL_BLOCK_FIELDS,
    REPAIR_BLOCK_FIELDS,
    BudgetedLLMClient,
)
from ..orchestrator.prompts import NO_FORMAT_INSTRUCTION
from ..payloads import (
    PROPOSAL_JSON_SCHEMA,
    REPAIR_PATCH_JSON_SCHEMA,
    ProposalPayload,
    RepairPatchPayload,
    coerce_payload,
    coerce_steps,
)
from ..schemas import LLMConfig, VerificationArtifact
from .schemas import EvalArm, EvalCase, EvalRunResult, EvalSubmission, GradeOutcome

_BASELINE_SYSTEM_PROMPT = (
    "You are an expert theoretical physicist. Solve the posed physics problem rigorously "
    "from first principles and verify your derivation symbolically in SymPy."
)


def _build_baseline_prompt(case: EvalCase) -> str:
    return (
        f"Problem: {case.full_problem_prompt()}\n\n"
        "Respond with a single JSON object containing keys: "
        "title, physical_regime, assumptions (list[str]), core_ansatz_latex, "
        "steps (list[{step_number, statement, latex}]), limiting_cases (list[str]), "
        "falsifiable_prediction, sympy_code.\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def _build_baseline_repair_prompt(
    case: EvalCase,
    sympy_code: str,
    stderr: str,
) -> str:
    return (
        f"Problem: {case.full_problem_prompt()}\n\n"
        f"Your previous SymPy verification script failed.\n"
        f"Failed SymPy code:\n{sympy_code}\n"
        f"Error:\n{stderr}\n"
        "Return JSON with keys: explanation, new_ansatz_latex, patched_sympy_code.\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def _build_baseline_candidate_prompt(
    case: EvalCase,
    attempt_index: int,
    prior_attempts: list[dict[str, str]],
) -> str:
    if attempt_index == 1 or not prior_attempts:
        return _build_baseline_prompt(case)
    history_lines = []
    for idx, prev in enumerate(prior_attempts[-3:], start=1):
        history_lines.append(
            f"- Prior attempt {idx} ({prev['status']}): ansatz={prev['ansatz'][:180]} | "
            f"note={prev['note'][:200]}"
        )
    history_block = "\n".join(history_lines)
    return (
        f"{_build_baseline_prompt(case)}\n\n"
        f"Independent Best-of-N Attempt #{attempt_index}:\n"
        f"{history_block}\n"
        "Derive the result independently using an alternative method or cross-check (fixing any "
        "earlier errors, algebraic slips, or weak assertions) and verify RESULT_EXPR rigorously in SymPy."
    )


def _candidate_rank(
    verification: VerificationArtifact,
    sympy_code: str,
) -> tuple[int, int, int, int]:
    return (
        1 if verification.status == "VERIFIED" else 0,
        1 if verification.trust_level != "SELF_VERIFIED_WEAK" else 0,
        1 if sympy_code.strip() else 0,
        -verification.repair_attempts,
    )


async def _noop_verifier(
    code: str,
    cadabra_code: str = "",
    lean4_code: str = "",
    timeout_seconds: float | None = None,
    repair_attempts: int = 0,
    patched_by: str | None = None,
) -> VerificationArtifact:
    del cadabra_code, lean4_code, timeout_seconds
    return VerificationArtifact(
        code=code,
        status="UNAVAILABLE",
        stderr="No domain verifier configured.",
        repair_attempts=repair_attempts,
        patched_by=patched_by,
    )


async def _noop_grader(
    case: EvalCase,
    submission: EvalSubmission,
    *,
    timeout_seconds: float = 5.0,
) -> GradeOutcome:
    del case, submission, timeout_seconds
    return GradeOutcome(
        ground_truth_passed=False,
        symbolic_oracle_status="SKIPPED",
        symbolic_oracle_detail="No domain grader configured.",
        criteria_score=0.0,
        criterion_results=[],
    )


def _identity_strength(artifact: VerificationArtifact, latex: str = "") -> VerificationArtifact:
    del latex
    return artifact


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
    """Execute a single-model baseline (1-shot, verify-repair, or budget-matched best-of-N)."""
    t0 = time.perf_counter()
    eff_system_prompt = system_prompt or _BASELINE_SYSTEM_PROMPT
    verify_fn = verifier or _noop_verifier
    grade_fn = grader or _noop_grader
    strength_fn = strength_checker or _identity_strength
    num_candidates = max(1, int(arm.baseline_candidates))
    requested_max_calls = (
        int(arm.baseline_max_calls)
        if arm.baseline_max_calls is not None
        else max(4, num_candidates * (arm.max_repair_retries + 2))
    )
    max_calls = max(4, requested_max_calls)
    budget = BudgetGuard(
        agent_ids=["baseline"],
        max_calls_per_agent=max_calls,
        closing_reserve=0,
        max_usd_budget=max_usd_budget,
    )
    llm = BudgetedLLMClient(
        config=llm_config,
        budget_guard=budget,
        decorrelation_preset="uniform",
        agent_ids=["baseline"],
    )
    fallback_count = 0

    def _on_fallback(_info: dict[str, Any]) -> None:
        nonlocal fallback_count
        fallback_count += 1

    llm.on_fallback = _on_fallback
    is_live = llm.is_live_provider
    eff_model = llm_config.effective_model()

    empty_fallback: dict[str, Any] = {
        "title": case.title,
        "physical_regime": case.domain,
        "assumptions": [],
        "core_ansatz_latex": "",
        "steps": [],
        "limiting_cases": [],
        "falsifiable_prediction": "",
        "sympy_code": "",
    }

    try:
        candidates: list[tuple[dict[str, Any], str, str, VerificationArtifact]] = []
        prior_summaries: list[dict[str, str]] = []
        last_failure_reason: str | None = None

        effective_candidates = num_candidates if is_live else 1
        for cand_idx in range(1, effective_candidates + 1):
            if budget.total_calls_used >= requested_max_calls or not budget.can_spend(
                "baseline", allow_reserve=True
            ):
                break
            try:
                call_res = await llm.call_agent_json_ex(
                    agent_id="baseline",
                    agent_Role_prompt=eff_system_prompt,
                    phase="baseline_solve",
                    generation=cand_idx,
                    purpose=f"Single-Model Baseline ({arm.name}, candidate {cand_idx}/{effective_candidates})",
                    user_prompt=_build_baseline_candidate_prompt(case, cand_idx, prior_summaries),
                    fallback_payload=case.smoke_payload,
                    allow_reserve=True,
                    json_schema=PROPOSAL_JSON_SCHEMA,
                    schema_name="vpi_proposal",
                    block_fields=PROPOSAL_BLOCK_FIELDS,
                    include_step_latex_blocks=True,
                )
            except QuotaExhaustedError:
                break

            # Anti-leakage guard: if a live provider failed and fell back, never credit smoke_payload.
            if is_live and call_res.fallback_reason is not None:
                last_failure_reason = call_res.fallback_reason
                prior_summaries.append(
                    {"status": "LLM_FAILED", "ansatz": "", "note": str(call_res.fallback_reason)}
                )
                continue

            payload = coerce_payload(
                call_res.data,
                ProposalPayload,
                empty_fallback,
                context=f"baseline:{case.case_id}:cand{cand_idx}",
            )
            sympy_code = str(payload.get("sympy_code") or "")
            ansatz_latex = str(payload.get("core_ansatz_latex") or "")

            verification = await verify_fn(
                sympy_code,
                cadabra_code="",
                lean4_code="",
                timeout_seconds=timeout_seconds,
            )
            verification = strength_fn(verification, ansatz_latex)

            if (
                verification.status == "FAILED"
                and arm.max_repair_retries > 0
                and is_live
            ):
                for attempt in range(1, arm.max_repair_retries + 1):
                    if (
                        verification.status != "FAILED"
                        or budget.total_calls_used >= requested_max_calls
                        or not budget.can_spend("baseline", allow_reserve=True)
                    ):
                        break
                    repair_fallback = {
                        "explanation": "",
                        "new_ansatz_latex": ansatz_latex,
                        "patched_sympy_code": sympy_code,
                    }
                    try:
                        patch_res = await llm.call_agent_json_ex(
                            agent_id="baseline",
                            agent_Role_prompt=eff_system_prompt,
                            phase="baseline_repair",
                            generation=cand_idx,
                            purpose=f"Single-Model Baseline Self-Repair (Cand {cand_idx}, Attempt {attempt})",
                            user_prompt=_build_baseline_repair_prompt(
                                case, sympy_code, verification.stderr
                            ),
                            fallback_payload=repair_fallback,
                            allow_reserve=True,
                            json_schema=REPAIR_PATCH_JSON_SCHEMA,
                            schema_name="vpi_repair_patch",
                            block_fields=REPAIR_BLOCK_FIELDS,
                        )
                    except QuotaExhaustedError:
                        break
                    if patch_res.fallback_reason is not None:
                        break
                    patch_data = coerce_payload(
                        patch_res.data,
                        RepairPatchPayload,
                        repair_fallback,
                        context=f"baseline_repair:{case.case_id}:cand{cand_idx}:attempt{attempt}",
                    )
                    patched_code = str(patch_data.get("patched_sympy_code") or "").strip()
                    if patched_code:
                        sympy_code = patched_code
                    if patch_data.get("new_ansatz_latex"):
                        ansatz_latex = str(patch_data["new_ansatz_latex"])
                    verification = await verify_fn(
                        sympy_code,
                        cadabra_code="",
                        lean4_code="",
                        timeout_seconds=timeout_seconds,
                        repair_attempts=attempt,
                        patched_by="baseline",
                    )
                    verification = strength_fn(verification, ansatz_latex)

            candidates.append((payload, ansatz_latex, sympy_code, verification))
            prior_summaries.append(
                {
                    "status": verification.status,
                    "ansatz": ansatz_latex,
                    "note": (verification.stderr or verification.stdout or "completed").strip(),
                }
            )

        if not candidates:
            cost = budget.cost_summary()
            return EvalRunResult(
                case_id=case.case_id,
                arm_name=arm.name,
                mode=arm.mode,
                search_mode="single_model",
                decorrelation_preset="uniform",
                provider=llm_config.provider,
                model=eff_model,
                is_live_run=is_live,
                status="FAILED",
                error=f"Live baseline call failed: {last_failure_reason or 'budget exhausted'}",
                ground_truth_passed=False,
                symbolic_oracle_status="SKIPPED",
                symbolic_oracle_detail="Skipped due to live provider failure.",
                internal_verified=False,
                false_positive=False,
                fallback_count=fallback_count,
                total_calls=budget.total_calls_used,
                prompt_tokens=int(cost["prompt_tokens"]),
                completion_tokens=int(cost["completion_tokens"]),
                estimated_cost_usd=float(cost["estimated_cost_usd"]),
                duration_seconds=round(time.perf_counter() - t0, 3),
            )

        payload, ansatz_latex, sympy_code, verification = max(
            candidates, key=lambda item: _candidate_rank(item[3], item[2])
        )

        steps = coerce_steps(payload.get("steps"), [])
        steps_text = "\n".join(
            f"{s.get('statement', '')} {s.get('latex', '')}" for s in steps
        )
        submission = EvalSubmission(
            title=str(payload.get("title") or ""),
            core_ansatz_latex=ansatz_latex,
            sympy_code=sympy_code,
            steps_text=steps_text,
            limiting_cases=[str(x) for x in (payload.get("limiting_cases") or [])],
            falsifiable_prediction=str(payload.get("falsifiable_prediction") or ""),
        )
        outcome = await grade_fn(
            case,
            submission,
            timeout_seconds=timeout_seconds,
        )
        internal_verified = verification.status == "VERIFIED"
        false_positive = internal_verified and not outcome.ground_truth_passed
        cost = budget.cost_summary()

        return EvalRunResult(
            case_id=case.case_id,
            arm_name=arm.name,
            mode=arm.mode,
            search_mode="single_model",
            decorrelation_preset="uniform",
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
            verification_trust_level=verification.trust_level,
            false_positive=false_positive,
            winning_proposal_id="BASELINE",
            fallback_count=fallback_count,
            total_calls=budget.total_calls_used,
            prompt_tokens=int(cost["prompt_tokens"]),
            completion_tokens=int(cost["completion_tokens"]),
            estimated_cost_usd=float(cost["estimated_cost_usd"]),
            duration_seconds=round(time.perf_counter() - t0, 3),
            extracted_ansatz=ansatz_latex,
        )
    except Exception as exc:  # noqa: BLE001
        cost = budget.cost_summary()
        return EvalRunResult(
            case_id=case.case_id,
            arm_name=arm.name,
            mode=arm.mode,
            search_mode="single_model",
            decorrelation_preset="uniform",
            provider=llm_config.provider,
            model=eff_model,
            is_live_run=is_live,
            status="FAILED",
            error=f"{type(exc).__name__}: {exc}",
            fallback_count=fallback_count,
            total_calls=budget.total_calls_used,
            prompt_tokens=int(cost["prompt_tokens"]),
            completion_tokens=int(cost["completion_tokens"]),
            estimated_cost_usd=float(cost["estimated_cost_usd"]),
            duration_seconds=round(time.perf_counter() - t0, 3),
        )
