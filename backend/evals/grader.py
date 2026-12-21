"""Independent sandboxed ground-truth grader for evaluation submissions."""

from __future__ import annotations

import ast
import asyncio
import re

from ..provers.sandbox import UnsafeVerificationCodeError, validate_verification_ast
from ..provers.sympy_prover import run_sympy_check
from .schemas import (
    CriterionResult,
    EvalCase,
    EvalSubmission,
    GradeOutcome,
    SymbolicOracleStatus,
)

ORACLE_WEIGHT = 2.0
_MAX_DETAIL_CHARS = 500


class _AssertionStripper(ast.NodeTransformer):
    """Replace all candidate `assert` statements with `pass` before attaching the independent oracle."""

    def visit_Assert(self, node: ast.Assert) -> ast.AST:  # noqa: N802
        return ast.copy_location(ast.Pass(), node)


def _assigns_target_name(stmt: ast.stmt, target_name: str) -> bool:
    if isinstance(stmt, ast.Assign):
        for target in stmt.targets:
            if isinstance(target, ast.Name) and target.id == target_name:
                return True
            if isinstance(target, (ast.Tuple, ast.List)):
                for elt in target.elts:
                    if isinstance(elt, ast.Name) and elt.id == target_name:
                        return True
    elif isinstance(stmt, (ast.AnnAssign, ast.AugAssign)):
        if isinstance(stmt.target, ast.Name) and stmt.target.id == target_name:
            return True
    return False


def has_result_expr_assignment(code: str, target_name: str = "RESULT_EXPR") -> bool:
    """Return True if `code` has a top-level assignment binding `target_name`."""
    if not code or not code.strip():
        return False
    tree = ast.parse(code, mode="exec")
    return any(_assigns_target_name(stmt, target_name) for stmt in tree.body)


def strip_assertions(code: str) -> str:
    """Parse `code`, replace every `assert` statement with `pass`, and return unparsed Python."""
    tree = ast.parse(code, mode="exec")
    transformed = _AssertionStripper().visit(tree)
    ast.fix_missing_locations(transformed)
    return ast.unparse(transformed)


def build_oracle_script(candidate_sympy_code: str, oracle_sympy_code: str) -> str:
    """Strip candidate assertions, AST-validate candidate code, and append the ground-truth oracle."""
    stripped = strip_assertions(candidate_sympy_code)
    validate_verification_ast(stripped, require_assertion=False)
    return (
        f"{stripped}\n\n"
        "# --- INDEPENDENT GROUND-TRUTH ORACLE ---\n"
        f"{oracle_sympy_code}"
    )


def evaluate_criteria(case: EvalCase, submission: EvalSubmission) -> list[CriterionResult]:
    """Evaluate all regex-based physical/structural criteria against the submission text."""
    corpus = submission.combined_text()
    results: list[CriterionResult] = []
    for crit in case.criteria:
        matched = bool(re.search(crit.pattern, corpus, flags=re.IGNORECASE | re.DOTALL))
        if crit.forbidden:
            passed = not matched
            detail = (
                "No forbidden terms found."
                if passed
                else f"Forbidden pattern matched: {crit.description}"
            )
        else:
            passed = matched
            detail = (
                f"Matched: {crit.description}"
                if passed
                else f"Missing expected pattern: {crit.description}"
            )
        results.append(
            CriterionResult(
                name=crit.name,
                passed=passed,
                required=crit.required,
                weight=crit.weight,
                detail=detail,
            )
        )
    return results


def _truncate(text: str, limit: int = _MAX_DETAIL_CHARS) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + "..."


def grade_submission(
    case: EvalCase,
    submission: EvalSubmission,
    *,
    timeout_seconds: float = 5.0,
    run_oracle: bool = True,
) -> GradeOutcome:
    """Independently grade a submission against `case` using the SymPy sandbox oracle + criteria."""
    criterion_results = evaluate_criteria(case, submission)

    oracle_status: SymbolicOracleStatus = "SKIPPED"
    oracle_detail = ""

    if run_oracle:
        code = (submission.sympy_code or "").strip()
        if not code:
            oracle_status = "MISSING_CONTRACT"
            oracle_detail = "Submission provided no sympy_code."
        else:
            try:
                has_contract = has_result_expr_assignment(code)
            except SyntaxError as exc:
                oracle_status = "FAILED"
                oracle_detail = f"SyntaxError in candidate sympy_code: {exc}"
            else:
                if not has_contract:
                    oracle_status = "MISSING_CONTRACT"
                    oracle_detail = "Candidate sympy_code did not assign top-level RESULT_EXPR."
                else:
                    try:
                        combined = build_oracle_script(code, case.oracle_sympy_code)
                    except (UnsafeVerificationCodeError, SyntaxError) as exc:
                        oracle_status = "FAILED"
                        oracle_detail = f"Sandbox AST validation rejected candidate code: {exc}"
                    else:
                        chk = run_sympy_check(combined, timeout_seconds=timeout_seconds)
                        if chk.status == "VERIFIED" and "ORACLE_PASS" in chk.stdout:
                            oracle_status = "PASSED"
                            oracle_detail = "Independent SymPy oracle passed."
                        else:
                            oracle_status = "FAILED"
                            oracle_detail = _truncate(
                                chk.stderr or chk.stdout or f"Oracle status: {chk.status}"
                            )

    total_weight = sum(c.weight for c in criterion_results) + (ORACLE_WEIGHT if run_oracle else 0.0)
    earned_weight = sum(c.weight for c in criterion_results if c.passed) + (
        ORACLE_WEIGHT if (run_oracle and oracle_status == "PASSED") else 0.0
    )
    criteria_score = round(earned_weight / total_weight, 4) if total_weight > 0 else 0.0

    required_ok = all(c.passed for c in criterion_results if c.required)
    ground_truth_passed = (oracle_status == "PASSED") and required_ok

    return GradeOutcome(
        ground_truth_passed=ground_truth_passed,
        symbolic_oracle_status=oracle_status,
        symbolic_oracle_detail=oracle_detail,
        criteria_score=min(1.0, max(0.0, criteria_score)),
        criterion_results=criterion_results,
    )


async def grade_submission_async(
    case: EvalCase,
    submission: EvalSubmission,
    *,
    timeout_seconds: float = 5.0,
    run_oracle: bool = True,
) -> GradeOutcome:
    """Async wrapper running `grade_submission` off the event loop."""
    return await asyncio.to_thread(
        grade_submission,
        case,
        submission,
        timeout_seconds=timeout_seconds,
        run_oracle=run_oracle,
    )
