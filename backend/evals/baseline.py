"""Single-model baseline runner (1-shot and verify-repair) for apples-to-apples VPI comparison."""

from __future__ import annotations

import time
from typing import Any

from ..budget import BudgetGuard
from ..llm_provider import BudgetedLLMClient
from ..orchestrator.prompts import NO_FORMAT_INSTRUCTION
from ..payloads import (
    PROPOSAL_JSON_SCHEMA,
    REPAIR_PATCH_JSON_SCHEMA,
    ProposalPayload,
    RepairPatchPayload,
    coerce_payload,
    coerce_steps,
)
from ..schemas import LLMConfig
from ..verifier import run_verification_suite_async
from .grader import grade_submission_async
from .schemas import EvalArm, EvalCase, EvalRunResult, EvalSubmission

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


async def run_single_model_baseline(
    case: EvalCase,
    arm: EvalArm,
    llm_config: LLMConfig,
    *,
    max_usd_budget: float | None = None,
    timeout_seconds: float = 5.0,
) -> EvalRunResult:
    """Execute a single-model baseline (1-shot or verify-repair) with identical budget & oracle grading."""
    t0 = time.perf_counter()
    max_calls = max(4, arm.max_repair_retries + 2)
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

    try:
        call_res = await llm.call_agent_json_ex(
            agent_id="baseline",
            agent_Role_prompt=_BASELINE_SYSTEM_PROMPT,
            phase="baseline_solve",
            generation=1,
            purpose=f"Single-Model Baseline ({arm.name})",
            user_prompt=_build_baseline_prompt(case),
            fallback_payload=case.smoke_payload,
            allow_reserve=True,
            json_schema=PROPOSAL_JSON_SCHEMA,
            schema_name="vpi_proposal",
        )

        # Anti-leakage guard: if a live provider failed and fell back, never credit smoke_payload.
        if is_live and call_res.fallback_reason is not None:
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
                error=f"Live baseline call failed: {call_res.fallback_reason}",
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
        payload = coerce_payload(
            call_res.data,
            ProposalPayload,
            empty_fallback,
            context=f"baseline:{case.case_id}",
        )
        sympy_code = str(payload.get("sympy_code") or "")
        ansatz_latex = str(payload.get("core_ansatz_latex") or "")

        verification = await run_verification_suite_async(
            sympy_code,
            "",
            "",
            timeout_seconds=timeout_seconds,
        )

        if (
            verification.status == "FAILED"
            and arm.max_repair_retries > 0
            and is_live
        ):
            for attempt in range(1, arm.max_repair_retries + 1):
                if verification.status != "FAILED" or not budget.can_spend("baseline", allow_reserve=True):
                    break
                repair_fallback = {
                    "explanation": "",
                    "new_ansatz_latex": ansatz_latex,
                    "patched_sympy_code": sympy_code,
                }
                patch_res = await llm.call_agent_json_ex(
                    agent_id="baseline",
                    agent_Role_prompt=_BASELINE_SYSTEM_PROMPT,
                    phase="baseline_repair",
                    generation=1,
                    purpose=f"Single-Model Baseline Self-Repair (Attempt {attempt})",
                    user_prompt=_build_baseline_repair_prompt(case, sympy_code, verification.stderr),
                    fallback_payload=repair_fallback,
                    allow_reserve=True,
                    json_schema=REPAIR_PATCH_JSON_SCHEMA,
                    schema_name="vpi_repair_patch",
                )
                if patch_res.fallback_reason is not None:
                    break
                patch_data = coerce_payload(
                    patch_res.data,
                    RepairPatchPayload,
                    repair_fallback,
                    context=f"baseline_repair:{case.case_id}:attempt{attempt}",
                )
                patched_code = str(patch_data.get("patched_sympy_code") or "").strip()
                if patched_code:
                    sympy_code = patched_code
                if patch_data.get("new_ansatz_latex"):
                    ansatz_latex = str(patch_data["new_ansatz_latex"])
                verification = await run_verification_suite_async(
                    sympy_code,
                    "",
                    "",
                    timeout_seconds=timeout_seconds,
                    repair_attempts=attempt,
                    patched_by="baseline",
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
        outcome = await grade_submission_async(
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
