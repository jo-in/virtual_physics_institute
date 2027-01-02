"""Independent sandboxed ground-truth grader for evaluation submissions."""

from __future__ import annotations

import ast
import asyncio
import io
import math
import re
import secrets
import tokenize

from agentic_science_core.evals.schemas import (
    CriterionResult,
    EvalCase,
    EvalSubmission,
    GradeOutcome,
    SymbolicOracleStatus,
)
from agentic_science_sandbox.sandbox import UnsafeVerificationCodeError, validate_verification_ast

from vpi_physics.verifiers.suite import get_verification_semaphore
from vpi_physics.verifiers.sympy_prover import run_sympy_check

ORACLE_WEIGHT = 2.0
_MAX_DETAIL_CHARS = 500
_ORACLE_PASS_CALL_RE = re.compile(r"""print\(\s*(['"])ORACLE_PASS\1\s*\)""")

_ALLOWED_SREPR_NAMES: frozenset[str] = frozenset(
    {
        "Symbol",
        "Dummy",
        "Wild",
        "Integer",
        "Rational",
        "Float",
        "Add",
        "Mul",
        "Pow",
        "Abs",
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "sinh",
        "cosh",
        "tanh",
        "coth",
        "sech",
        "csch",
        "asin",
        "acos",
        "atan",
        "atan2",
        "acot",
        "asinh",
        "acosh",
        "atanh",
        "exp",
        "log",
        "ln",
        "sqrt",
        "cbrt",
        "root",
        "pi",
        "E",
        "I",
        "oo",
        "zoo",
        "nan",
        "EulerGamma",
        "GoldenRatio",
        "Catalan",
        "Function",
        "Derivative",
        "Integral",
        "Sum",
        "Product",
        "Piecewise",
        "ExprCondPair",
        "Eq",
        "Ne",
        "Lt",
        "Le",
        "Gt",
        "Ge",
        "Equality",
        "Unequality",
        "StrictLessThan",
        "LessThan",
        "StrictGreaterThan",
        "GreaterThan",
        "And",
        "Or",
        "Not",
        "true",
        "false",
        "Tuple",
        "Matrix",
        "ImmutableDenseMatrix",
        "gamma",
        "loggamma",
        "zeta",
        "erf",
        "erfc",
        "erfi",
        "besselj",
        "bessely",
        "besseli",
        "besselk",
        "factorial",
        "binomial",
        "LambertW",
        "Heaviside",
        "DiracDelta",
        "sign",
        "re",
        "im",
        "conjugate",
        "floor",
        "ceiling",
        "Mod",
        "Max",
        "Min",
        "Order",
        "O",
        "polylog",
        "hyper",
        "meijerg",
        "Si",
        "Ci",
        "Ei",
        "li",
        "elliptic_k",
        "elliptic_e",
        "elliptic_f",
        "elliptic_pi",
    }
)


class _AssertionStripper(ast.NodeTransformer):
    """Replace all candidate `assert` statements with `pass` before attaching the independent oracle."""

    def visit_Assert(self, node: ast.Assert) -> ast.AST:  # noqa: N802
        return ast.copy_location(ast.Pass(), node)


def _reject_non_ascii_identifiers(code: str) -> None:
    """Reject non-ASCII NAME tokens before Python NFKC-normalizes them during ast.parse()."""
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.NAME and not tok.string.isascii():
                raise UnsafeVerificationCodeError(
                    f"Non-ASCII identifier '{tok.string}' is disallowed in candidate code."
                )
    except tokenize.TokenError:
        pass


def _assigns_target_name(stmt: ast.stmt, target_name: str) -> bool:
    if isinstance(stmt, ast.Assign):
        for target in stmt.targets:
            if isinstance(target, ast.Name) and target.id == target_name:
                return True
            if isinstance(target, (ast.Tuple, ast.List)):
                for elt in target.elts:
                    if isinstance(elt, ast.Name) and elt.id == target_name:
                        return True
    elif isinstance(stmt, ast.AnnAssign):
        if (
            stmt.value is not None
            and isinstance(stmt.target, ast.Name)
            and stmt.target.id == target_name
        ):
            return True
    elif isinstance(stmt, ast.AugAssign):
        if isinstance(stmt.target, ast.Name) and stmt.target.id == target_name:
            return True
    return False


def has_result_expr_assignment(code: str, target_name: str = "RESULT_EXPR") -> bool:
    """Return True if `code` has a top-level assignment binding `target_name`."""
    if not code or not code.strip():
        return False
    _reject_non_ascii_identifiers(code)
    tree = ast.parse(code, mode="exec")
    return any(_assigns_target_name(stmt, target_name) for stmt in tree.body)


def strip_assertions(code: str) -> str:
    """Parse `code`, replace every `assert` statement with `pass`, and return unparsed Python."""
    _reject_non_ascii_identifiers(code)
    tree = ast.parse(code, mode="exec")
    transformed = _AssertionStripper().visit(tree)
    ast.fix_missing_locations(transformed)
    return ast.unparse(transformed)


def build_oracle_script(candidate_sympy_code: str, oracle_sympy_code: str) -> str:
    """Strip candidate assertions, AST-validate candidate code, and append the ground-truth oracle."""
    validate_verification_ast(candidate_sympy_code, require_assertion=False)
    stripped = strip_assertions(candidate_sympy_code)
    validate_verification_ast(stripped, require_assertion=False)
    return (
        f"{stripped}\n\n"
        "# --- INDEPENDENT GROUND-TRUTH ORACLE ---\n"
        f"{oracle_sympy_code}"
    )


def _build_result_extract_epilogue(
    target_variable: str,
    marker: str,
    *,
    header: str = "VPI ISOLATED RESULT EXTRACTOR",
    label: str | None = None,
) -> str:
    """Build the shared Step-1 isolated result serialization epilogue for SymPy scripts.

    Checks ``MatrixBase`` before ``Basic`` so every SymPy matrix subclass (including
    ``ImmutableSparseMatrix``) normalizes to ``ImmutableDenseMatrix`` for ``srepr`` validation.
    """
    marker_lit = repr(marker)
    err_label = label or target_variable
    return (
        f"\n\n# --- {header} ---\n"
        "import sympy as _vpi_ext_sp\n"
        f"_vpi_ext_res = {target_variable}\n"
        "if isinstance(_vpi_ext_res, bool):\n"
        f'    raise ValueError("{err_label} cannot be bool")\n'
        "elif isinstance(_vpi_ext_res, int):\n"
        f"    print('\\n' + {marker_lit} + 'int:' + repr(int(_vpi_ext_res)))\n"
        "elif isinstance(_vpi_ext_res, float):\n"
        f"    print('\\n' + {marker_lit} + 'float:' + repr(float(_vpi_ext_res)))\n"
        "elif isinstance(_vpi_ext_res, complex):\n"
        f"    print('\\n' + {marker_lit} + 'complex:' + repr(complex(_vpi_ext_res)))\n"
        "elif isinstance(_vpi_ext_res, _vpi_ext_sp.MatrixBase):\n"
        f"    print('\\n' + {marker_lit} + 'srepr:' + _vpi_ext_sp.srepr(_vpi_ext_sp.ImmutableDenseMatrix(_vpi_ext_res)))\n"
        "elif isinstance(_vpi_ext_res, _vpi_ext_sp.Basic):\n"
        f"    print('\\n' + {marker_lit} + 'srepr:' + _vpi_ext_sp.srepr(_vpi_ext_res))\n"
        "else:\n"
        "    if repr(_vpi_ext_res) in ('True', 'False', 'np.True_', 'np.False_'):\n"
        f'        raise ValueError("{err_label} cannot be bool")\n'
        "    _vpi_ext_c = complex(_vpi_ext_res)\n"
        "    if _vpi_ext_c.imag == 0.0:\n"
        f"        print('\\n' + {marker_lit} + 'float:' + repr(float(_vpi_ext_c.real)))\n"
        "    else:\n"
        f"        print('\\n' + {marker_lit} + 'complex:' + repr(_vpi_ext_c))\n"
    )


def build_candidate_extract_script(candidate_sympy_code: str, marker: str) -> str:
    """Build Step-1 isolated candidate script that serializes `RESULT_EXPR` to a tagged stdout line."""
    validate_verification_ast(candidate_sympy_code, require_assertion=False)
    stripped = strip_assertions(candidate_sympy_code)
    validate_verification_ast(stripped, require_assertion=False)
    return stripped + _build_result_extract_epilogue("RESULT_EXPR", marker)


def _validate_srepr_expr(srepr_text: str) -> set[str]:
    """Strictly AST-validate a SymPy `srepr` expression and return referenced SymPy symbol names."""
    if not srepr_text or len(srepr_text) > 20_000:
        raise UnsafeVerificationCodeError("Serialized RESULT_EXPR is empty or exceeds size limit.")
    try:
        parsed = ast.parse(srepr_text, mode="eval")
    except SyntaxError as exc:
        raise UnsafeVerificationCodeError(f"Invalid serialized RESULT_EXPR syntax: {exc}") from exc

    names: set[str] = set()

    def _walk(node: ast.AST) -> None:
        if isinstance(node, ast.Expression):
            _walk(node.body)
            return
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str, bool)):
                if isinstance(node.value, str) and len(node.value) > 200:
                    raise UnsafeVerificationCodeError("String literal too long in serialized RESULT_EXPR.")
                return
            raise UnsafeVerificationCodeError("Disallowed constant type in serialized RESULT_EXPR.")
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.USub, ast.UAdd)):
                raise UnsafeVerificationCodeError("Disallowed unary operator in serialized RESULT_EXPR.")
            _walk(node.operand)
            return
        if isinstance(node, (ast.Tuple, ast.List)):
            for elt in node.elts:
                _walk(elt)
            return
        if isinstance(node, ast.Name):
            if node.id not in _ALLOWED_SREPR_NAMES:
                raise UnsafeVerificationCodeError(
                    f"Disallowed name '{node.id}' in serialized RESULT_EXPR."
                )
            names.add(node.id)
            return
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id not in _ALLOWED_SREPR_NAMES:
                    raise UnsafeVerificationCodeError(
                        f"Disallowed constructor '{node.func.id}' in serialized RESULT_EXPR."
                    )
                names.add(node.func.id)
            elif (
                isinstance(node.func, ast.Call)
                and isinstance(node.func.func, ast.Name)
                and node.func.func.id == "Function"
                and len(node.func.args) == 1
                and isinstance(node.func.args[0], ast.Constant)
                and isinstance(node.func.args[0].value, str)
                and not node.func.args[0].value.startswith("_")
                and not node.func.keywords
            ):
                names.add("Function")
            else:
                raise UnsafeVerificationCodeError("Disallowed call target in serialized RESULT_EXPR.")
            for arg in node.args:
                if isinstance(arg, ast.Starred):
                    raise UnsafeVerificationCodeError("Starred args disallowed in serialized RESULT_EXPR.")
                _walk(arg)
            for kw in node.keywords:
                if kw.arg is None or kw.arg.startswith("_"):
                    raise UnsafeVerificationCodeError("Disallowed keyword arg in serialized RESULT_EXPR.")
                _walk(kw.value)
            return
        raise UnsafeVerificationCodeError(
            f"Disallowed AST node '{type(node).__name__}' in serialized RESULT_EXPR."
        )

    _walk(parsed)
    return names


def _parse_extracted_result(stdout: str, marker: str) -> tuple[str, str]:
    """Extract the final `(kind, payload)` pair emitted by `build_candidate_extract_script`."""
    matched: str | None = None
    for line in (stdout or "").splitlines():
        if line.startswith(marker):
            matched = line[len(marker) :]
    if matched is None:
        raise ValueError("Candidate script did not emit a serialized RESULT_EXPR.")
    kind, sep, payload = matched.partition(":")
    if not sep or kind not in {"int", "float", "complex", "srepr"}:
        raise ValueError("Malformed serialized RESULT_EXPR payload.")
    return kind, payload.strip()


def build_isolated_oracle_script(
    extracted_kind: str,
    extracted_payload: str,
    oracle_sympy_code: str,
    pass_token: str,
) -> str:
    """Build Step-2 clean oracle script binding only the validated serialized `RESULT_EXPR`."""
    if extracted_kind == "int":
        val_int = int(extracted_payload)
        binding = f"RESULT_EXPR = {val_int!r}\n"
    elif extracted_kind == "float":
        val_float = float(extracted_payload)
        if not math.isfinite(val_float):
            raise UnsafeVerificationCodeError("Candidate RESULT_EXPR is not finite.")
        binding = f"RESULT_EXPR = {val_float!r}\n"
    elif extracted_kind == "complex":
        val_complex = complex(extracted_payload)
        if not (math.isfinite(val_complex.real) and math.isfinite(val_complex.imag)):
            raise UnsafeVerificationCodeError("Candidate RESULT_EXPR is not finite.")
        binding = f"RESULT_EXPR = {val_complex!r}\n"
    elif extracted_kind == "srepr":
        sympy_names = _validate_srepr_expr(extracted_payload)
        top_level_names = sorted(sympy_names - {"ExprCondPair"})
        import_lines: list[str] = []
        if top_level_names:
            import_lines.append(f"from sympy import {', '.join(top_level_names)}\n")
        if "ExprCondPair" in sympy_names:
            import_lines.append("from sympy.functions.elementary.piecewise import ExprCondPair\n")
        binding = f"{''.join(import_lines)}RESULT_EXPR = {extracted_payload}\n"
    else:
        raise UnsafeVerificationCodeError(f"Unsupported serialized RESULT_EXPR kind: {extracted_kind}")

    tagged_oracle = _ORACLE_PASS_CALL_RE.sub(f"print({pass_token!r})", oracle_sympy_code)
    if pass_token not in tagged_oracle:
        tagged_oracle = f"{tagged_oracle}\nprint({pass_token!r})\n"
    return (
        f"{binding}\n"
        "# --- INDEPENDENT GROUND-TRUTH ORACLE (ISOLATED) ---\n"
        f"{tagged_oracle}"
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
            except (SyntaxError, UnsafeVerificationCodeError) as exc:
                oracle_status = "FAILED"
                oracle_detail = f"Invalid candidate sympy_code: {exc}"
            else:
                if not has_contract:
                    oracle_status = "MISSING_CONTRACT"
                    oracle_detail = "Candidate sympy_code did not assign top-level RESULT_EXPR."
                else:
                    extract_marker = f"__VPI_RES_{secrets.token_hex(8)}__:"
                    pass_token = f"ORACLE_PASS_{secrets.token_hex(8)}"
                    try:
                        extract_script = build_candidate_extract_script(code, extract_marker)
                    except (UnsafeVerificationCodeError, SyntaxError) as exc:
                        oracle_status = "FAILED"
                        oracle_detail = f"Sandbox AST validation rejected candidate code: {exc}"
                    else:
                        chk1 = run_sympy_check(
                            extract_script,
                            timeout_seconds=timeout_seconds,
                            require_assertion=False,
                        )
                        if chk1.status not in ("VERIFIED", "WARNING"):
                            oracle_status = "FAILED"
                            oracle_detail = _truncate(
                                chk1.stderr or chk1.stdout or f"Candidate extraction status: {chk1.status}"
                            )
                        else:
                            try:
                                kind, payload = _parse_extracted_result(chk1.stdout, extract_marker)
                                oracle_script = build_isolated_oracle_script(
                                    kind, payload, case.oracle_sympy_code, pass_token
                                )
                            except (UnsafeVerificationCodeError, ValueError) as exc:
                                oracle_status = "FAILED"
                                oracle_detail = f"Candidate RESULT_EXPR validation failed: {exc}"
                            else:
                                chk2 = run_sympy_check(
                                    oracle_script,
                                    timeout_seconds=timeout_seconds,
                                    require_assertion=True,
                                )
                                if chk2.status == "VERIFIED" and pass_token in chk2.stdout:
                                    oracle_status = "PASSED"
                                    oracle_detail = "Independent SymPy oracle passed."
                                else:
                                    oracle_status = "FAILED"
                                    oracle_detail = _truncate(
                                        chk2.stderr or chk2.stdout or f"Oracle status: {chk2.status}"
                                    )

    total_weight = sum(c.weight for c in criterion_results) + (ORACLE_WEIGHT if run_oracle else 0.0)
    earned_weight = sum(c.weight for c in criterion_results if c.passed) + (
        ORACLE_WEIGHT if (run_oracle and oracle_status == "PASSED") else 0.0
    )
    criteria_score = round(earned_weight / total_weight, 4) if total_weight > 0 else 0.0

    required_ok = all(c.passed for c in criterion_results if c.required)
    ground_truth_passed = ((oracle_status == "PASSED") if run_oracle else True) and required_ok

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
    """Async wrapper running `grade_submission` off the event loop (bounded by verification semaphore)."""
    if run_oracle:
        sem = get_verification_semaphore()
        async with sem:
            return await asyncio.to_thread(
                grade_submission,
                case,
                submission,
                timeout_seconds=timeout_seconds,
                run_oracle=run_oracle,
            )
    return await asyncio.to_thread(
        grade_submission,
        case,
        submission,
        timeout_seconds=timeout_seconds,
        run_oracle=run_oracle,
    )
