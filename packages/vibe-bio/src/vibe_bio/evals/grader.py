"""Two-process isolated ground-truth grader for VIBE bioengineering evaluations."""

from __future__ import annotations

import ast
import asyncio
import json
import math
import re
import secrets
from typing import Any

from agentic_science_core.evals.schemas import (
    CriterionResult,
    EvalCase,
    EvalCriterion,
    GradeOutcome,
    SymbolicOracleStatus,
)
from agentic_science_sandbox.sandbox import get_verification_semaphore

from vibe_bio.sandbox_plugin import run_bio_compute
from vibe_bio.verifiers.bio_kb_verifier import extract_canonical_entities_from_text

_ALLOWED_SREPR_CALLS: frozenset[str] = frozenset(
    {
        "Symbol",
        "Integer",
        "Float",
        "Rational",
        "Add",
        "Mul",
        "Pow",
        "sin",
        "cos",
        "tan",
        "exp",
        "log",
        "sqrt",
        "Abs",
        "pi",
        "E",
        "I",
        "oo",
        "nan",
        "zoo",
    }
)


def _is_safe_srepr(expr_str: str) -> bool:
    """Validate that a serialized `sympy.srepr` string contains only pure SymPy constructors & literals."""
    if not expr_str or len(expr_str) > 8_000:
        return False
    try:
        tree = ast.parse(expr_str, mode="eval")
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, (ast.Expression, ast.Constant, ast.Tuple, ast.List, ast.UnaryOp, ast.UAdd, ast.USub, ast.Load, ast.keyword)):
            continue
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _ALLOWED_SREPR_CALLS:
                return False
            continue
        if isinstance(node, ast.Name):
            if node.id not in _ALLOWED_SREPR_CALLS and node.id not in ("True", "False", "None"):
                return False
            continue
        return False
    return True


def _assigns_variable(code: str, name: str) -> bool:
    """Return True if `code` parses and assigns `name` at module scope."""
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == name:
                    return True
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            if isinstance(node.target, ast.Name) and node.target.id == name:
                return True
    return False


async def _extract_candidate_result_isolated(
    code: str,
    target_var: str,
    *,
    timeout_seconds: float,
) -> tuple[bool, str, str, str]:
    """Run candidate code in an isolated sandbox to extract `target_var` (or fallback `RESULT_EXPR`).

    Returns `(ok, kind, serialized_value, error_detail)` where `kind` is `"float"` or `"srepr"`.
    """
    alt_var = "RESULT_EXPR" if target_var != "RESULT_EXPR" else "RESULT_METRIC"
    if _assigns_variable(code, target_var):
        chosen_var = target_var
    elif _assigns_variable(code, alt_var):
        chosen_var = alt_var
    else:
        return False, "", "", f"Missing target variable {target_var}."

    token = f"__VIBE_EVAL_{secrets.token_hex(12)}__="
    extract_script = (
        f"{code.strip()}\n\n"
        "import json as _vjson\n"
        f"_vval = {chosen_var}\n"
        "if isinstance(_vval, (int, float)) and not isinstance(_vval, bool):\n"
        f"    print('{token}' + _vjson.dumps({{'kind': 'float', 'val': float(_vval)}}))\n"
        "else:\n"
        "    import sympy as _vsp\n"
        "    if isinstance(_vval, _vsp.Basic):\n"
        f"        print('{token}' + _vjson.dumps({{'kind': 'srepr', 'val': _vsp.srepr(_vval)}}))\n"
        "    else:\n"
        f"        print('{token}' + _vjson.dumps({{'kind': 'float', 'val': float(_vval)}}))\n"
    )
    sem = get_verification_semaphore()
    async with sem:
        res = await asyncio.to_thread(
            run_bio_compute,
            extract_script,
            timeout_seconds=timeout_seconds,
            require_assertion=False,
        )
    if res.status != "VERIFIED" or not res.stdout:
        return False, "", "", (res.stderr or f"Candidate script failed to compute {target_var}.").strip()
    for line in reversed(res.stdout.splitlines()):
        if line.startswith(token):
            try:
                payload = json.loads(line[len(token) :].strip())
            except json.JSONDecodeError:
                return False, "", "", "Malformed serialized candidate output."
            kind = str(payload.get("kind", ""))
            val = payload.get("val")
            if kind == "float":
                try:
                    fval = float(val)
                except (TypeError, ValueError):
                    return False, "", "", "Candidate numeric result is not a valid float."
                if not math.isfinite(fval):
                    return False, "", "", f"Candidate numeric result is non-finite ({val})."
                return True, "float", repr(fval), ""
            if kind == "srepr" and isinstance(val, str) and _is_safe_srepr(val):
                return True, "srepr", val, ""
            return False, "", "", "Unsafe or unsupported symbolic candidate output."
    return False, "", "", f"Candidate script did not emit target variable {target_var}."


async def _run_isolated_oracle(
    oracle_code: str,
    target_var: str,
    kind: str,
    serialized: str,
    *,
    timeout_seconds: float,
) -> tuple[bool, str]:
    """Execute `oracle_code` in a clean second sandbox subprocess with the extracted value bound."""
    if kind == "srepr":
        bind_block = (
            "from sympy import Symbol, Integer, Float, Rational, Add, Mul, Pow, "
            "sin, cos, tan, exp, log, sqrt, Abs, pi, E, I, oo, nan, zoo\n"
            f"_BOUND_RESULT = {serialized}\n"
        )
    else:
        bind_block = f"_BOUND_RESULT = {serialized}\n"
    oracle_script = (
        f"{bind_block}"
        f"{target_var} = _BOUND_RESULT\n"
        "RESULT_METRIC = _BOUND_RESULT\n"
        "RESULT_EXPR = _BOUND_RESULT\n\n"
        f"{oracle_code.strip()}\n"
    )
    sem = get_verification_semaphore()
    async with sem:
        res = await asyncio.to_thread(
            run_bio_compute,
            oracle_script,
            timeout_seconds=timeout_seconds,
            require_assertion=True,
        )
    if res.status == "VERIFIED" and "ORACLE_PASS" in (res.stdout or ""):
        return True, "Oracle passed."
    return False, (res.stderr or res.stdout or "Oracle assertion failed.").strip()[:300]


def _evaluate_criteria(criteria: list[EvalCriterion], text: str) -> list[CriterionResult]:
    results: list[CriterionResult] = []
    for crit in criteria:
        matched = re.search(crit.pattern, text, re.IGNORECASE | re.DOTALL) is not None
        passed = (not matched) if crit.forbidden else matched
        detail = (
            ("Forbidden pattern absent." if passed else f"Triggered forbidden pattern: {crit.description}")
            if crit.forbidden
            else (crit.description if passed else f"Missing required element: {crit.description}")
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


async def _grade_generic_bio_submission(
    target: Any,
    *,
    timeout_seconds: float,
) -> GradeOutcome:
    """Fallback bio rigor grader when `case` has no explicit oracle or criteria."""
    text = (
        target.combined_text()
        if hasattr(target, "combined_text") and callable(target.combined_text)
        else str(target or "")
    )
    lowered = text.lower()
    criterion_results: list[CriterionResult] = []

    entities = extract_canonical_entities_from_text(text)
    ent_ok = len(entities) > 0
    criterion_results.append(
        CriterionResult(
            name="canonical_entity_grounded",
            passed=ent_ok,
            required=True,
            weight=1.0,
            detail=(
                f"Detected {len(entities)} canonical registry accession(s)."
                if ent_ok
                else "No canonical registry accessions (UniProt/HGNC/NCBI_Tax/PDB/ChEMBL) found."
            ),
        )
    )

    counter_ok = any(
        tok in lowered for tok in ("counter-screen", "counterscreen", "isogenic", "negative control")
    )
    criterion_results.append(
        CriterionResult(
            name="counter_screen_included",
            passed=counter_ok,
            required=True,
            weight=1.0,
            detail=(
                "Disambiguating counter-screen / negative control included."
                if counter_ok
                else "Missing counter-screen or negative control specification."
            ),
        )
    )

    confounder_ok = ("confounder" in lowered or "artifact" in lowered or "dilution" in lowered) and (
        "abort" in lowered or "falsif" in lowered
    )
    criterion_results.append(
        CriterionResult(
            name="confounder_and_abort_addressed",
            passed=confounder_ok,
            required=True,
            weight=1.0,
            detail=(
                "Dominant confounder and abort/falsification criterion addressed."
                if confounder_ok
                else "Missing dominant confounder or abort/falsification threshold."
            ),
        )
    )

    code = str(
        getattr(target, "sympy_code", "")
        or getattr(target, "bio_compute_code", "")
        or ""
    ).strip()
    oracle_status: SymbolicOracleStatus = "SKIPPED"
    oracle_detail = "No quantitative bio_compute script submitted."
    compute_ok = True
    if code:
        sem = get_verification_semaphore()
        async with sem:
            res = await asyncio.to_thread(
                run_bio_compute,
                code,
                timeout_seconds=timeout_seconds,
                require_assertion=True,
            )
        compute_ok = res.status == "VERIFIED"
        oracle_status = "PASSED" if compute_ok else "FAILED"
        oracle_detail = (
            res.stdout.strip()[:240]
            if compute_ok
            else f"bio_compute failed: {(res.stderr or 'unknown error')[:240]}"
        )
        criterion_results.append(
            CriterionResult(
                name="bio_compute_verified",
                passed=compute_ok,
                required=True,
                weight=1.0,
                detail=oracle_detail,
            )
        )

    criteria_score = round(
        sum(c.weight for c in criterion_results if c.passed)
        / max(1e-9, sum(c.weight for c in criterion_results)),
        4,
    )
    ground_truth_passed = criteria_score >= 0.75 and compute_ok
    return GradeOutcome(
        ground_truth_passed=ground_truth_passed,
        symbolic_oracle_status=oracle_status,
        symbolic_oracle_detail=oracle_detail,
        criteria_score=criteria_score,
        criterion_results=criterion_results,
    )


async def grade_bio_submission_async(
    case: Any,
    submission: Any = None,
    *,
    timeout_seconds: float = 15.0,
) -> GradeOutcome:
    """Grade a VIBE submission matching Core's `(case, submission, *, timeout_seconds) -> GradeOutcome` contract."""
    if submission is None or not isinstance(case, EvalCase):
        target = submission if submission is not None else case
        return await _grade_generic_bio_submission(target, timeout_seconds=timeout_seconds)

    text = (
        submission.combined_text()
        if hasattr(submission, "combined_text") and callable(submission.combined_text)
        else str(submission or "")
    )
    criterion_results = _evaluate_criteria(case.criteria, text)
    total_w = sum(c.weight for c in criterion_results)
    criteria_score = (
        round(sum(c.weight for c in criterion_results if c.passed) / total_w, 4)
        if total_w > 0
        else 1.0
    )
    required_criteria_ok = all(c.passed for c in criterion_results if c.required)

    oracle_code = (case.oracle_sympy_code or "").strip()
    if not oracle_code:
        return GradeOutcome(
            ground_truth_passed=required_criteria_ok,
            symbolic_oracle_status="SKIPPED",
            symbolic_oracle_detail="Case has no symbolic/numeric oracle.",
            criteria_score=criteria_score,
            criterion_results=criterion_results,
        )

    code = str(
        getattr(submission, "sympy_code", "")
        or getattr(submission, "bio_compute_code", "")
        or ""
    ).strip()
    target_var = getattr(case, "target_variable", "RESULT_METRIC") or "RESULT_METRIC"
    if not code:
        return GradeOutcome(
            ground_truth_passed=False,
            symbolic_oracle_status="MISSING_CONTRACT",
            symbolic_oracle_detail=f"Submission omitted code assigning `{target_var}`.",
            criteria_score=criteria_score,
            criterion_results=criterion_results,
        )

    ok, kind, serialized, extract_err = await _extract_candidate_result_isolated(
        code, target_var, timeout_seconds=timeout_seconds
    )
    if not ok:
        status: SymbolicOracleStatus = (
            "MISSING_CONTRACT" if "Missing target variable" in extract_err else "FAILED"
        )
        return GradeOutcome(
            ground_truth_passed=False,
            symbolic_oracle_status=status,
            symbolic_oracle_detail=extract_err[:300],
            criteria_score=criteria_score,
            criterion_results=criterion_results,
        )

    oracle_ok, oracle_detail = await _run_isolated_oracle(
        oracle_code,
        target_var,
        kind,
        serialized,
        timeout_seconds=timeout_seconds,
    )
    return GradeOutcome(
        ground_truth_passed=oracle_ok and required_criteria_ok,
        symbolic_oracle_status="PASSED" if oracle_ok else "FAILED",
        symbolic_oracle_detail=oracle_detail,
        criteria_score=criteria_score,
        criterion_results=criterion_results,
    )
