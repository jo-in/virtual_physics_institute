"""Phase 0 Frozen Physics Constraint Spec authoring, parsing, and sandbox evaluation."""

from __future__ import annotations

import ast
import asyncio
import keyword
import math
import re
import secrets
from typing import Any, get_args

from agentic_science_core.orchestrator.prompts import NO_FORMAT_INSTRUCTION
from agentic_science_core.schemas import ArxivPaper, SpecCheckCategory, SpecCheckResult
from agentic_science_sandbox.sandbox import (
    FORBIDDEN_BUILTINS,
    FORBIDDEN_NAMES,
    UnsafeVerificationCodeError,
    validate_verification_ast,
)
from pydantic import BaseModel, Field, field_validator

from vpi_physics.evals.grader import (
    _parse_extracted_result,
    _reject_non_ascii_identifiers,
    _validate_srepr_expr,
)
from vpi_physics.verifiers.suite import get_verification_semaphore
from vpi_physics.verifiers.sympy_prover import run_sympy_check

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_VALID_SPEC_CATEGORIES: frozenset[str] = frozenset(get_args(SpecCheckCategory))
MAX_SPEC_CHECKS = 20
MAX_SPEC_CHECK_CODE_CHARS = 8_000
MAX_SPEC_EXPECTED_SYMBOLS = 24
MAX_SPEC_CONVENTIONS = 20
_ALLOWED_SYMBOL_ASSUMPTIONS: frozenset[str] = frozenset(
    {
        "positive=True",
        "real=True",
        "nonnegative=True",
        "integer=True",
    }
)
_DEFAULT_SYMBOL_ASSUMPTION = "real=True"


def _is_safe_identifier(name: str) -> bool:
    """Return True iff `name` is a valid, non-keyword, AST-sandbox-safe Python identifier."""
    return bool(
        _IDENT_RE.match(name)
        and not keyword.iskeyword(name)
        and not name.startswith("__")
        and name not in FORBIDDEN_BUILTINS
        and name not in FORBIDDEN_NAMES
    )


def _sanitize_assumption(raw: Any) -> str:
    """Keep only allow-listed SymPy Symbol assumption kwargs, defaulting to `real=True`."""
    if not isinstance(raw, str):
        return _DEFAULT_SYMBOL_ASSUMPTION
    tokens: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        cleaned = re.sub(r"\s+", "", part.strip())
        if cleaned in _ALLOWED_SYMBOL_ASSUMPTIONS and cleaned not in seen:
            seen.add(cleaned)
            tokens.append(cleaned)
    if not tokens:
        return _DEFAULT_SYMBOL_ASSUMPTION
    return ", ".join(tokens)


class ConstraintCheckSpec(BaseModel):
    """A single frozen SymPy verification check belonging to a Phase 0 constraint spec."""

    name: str
    category: SpecCheckCategory = "limit"
    description: str = ""
    sympy_code: str
    required: bool = True


class PhysicsConstraintSpec(BaseModel):
    """Frozen Phase 0 physics contract against which candidate proposals are evaluated."""

    title: str = ""
    conventions: dict[str, str] = Field(default_factory=dict)
    target_quantity: str = ""
    target_variable: str = Field(default="RESULT_EXPR", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    expected_symbols: list[str] = Field(default_factory=list)
    symbol_assumptions: dict[str, str] = Field(default_factory=dict)
    checks: list[ConstraintCheckSpec] = Field(default_factory=list)
    frozen: bool = True
    approved_by_user: bool = False
    authored_by: str = ""

    @field_validator("target_variable")
    @classmethod
    def _validate_target_variable(cls, value: str) -> str:
        if not _is_safe_identifier(value):
            raise ValueError(
                f"target_variable {value!r} must be a valid non-keyword, sandbox-safe identifier."
            )
        return value

    def prompt_contract(self) -> str:
        """Render the frozen contract so proposers know the exact variable, symbols, and checks."""
        lines: list[str] = []
        header = f"Frozen Physics Constraint Spec: {self.title}" if self.title else "Frozen Physics Constraint Spec"
        lines.append(header)
        if self.target_quantity:
            lines.append(f"Target Quantity: {self.target_quantity}")
        lines.append(
            f"Target Variable Contract: Assign your final symbolic expression to `{self.target_variable}` "
            "at top level in your `sympy_code`."
        )
        if self.conventions:
            lines.append("Conventions:")
            for key, val in self.conventions.items():
                lines.append(f"  - {key}: {val}")
        if self.expected_symbols:
            sym_parts: list[str] = []
            for sym in self.expected_symbols:
                assumption = _sanitize_assumption(self.symbol_assumptions.get(sym))
                sym_parts.append(f"{sym} ({assumption})")
            lines.append("Expected Symbols: " + ", ".join(sym_parts))
        if self.checks:
            lines.append("Frozen Verification Checks:")
            for chk in self.checks:
                req_tag = "required" if chk.required else "optional"
                desc = f": {chk.description}" if chk.description else ""
                lines.append(f"  - [{chk.category}] {chk.name} ({req_tag}){desc}")
        return "\n".join(lines)


def validate_client_constraint_spec(raw: dict[str, Any]) -> PhysicsConstraintSpec:
    """Strictly validate and bound a client-supplied Phase 0 PhysicsConstraintSpec."""
    spec = PhysicsConstraintSpec.model_validate(raw)
    if len(spec.title) > 240:
        raise ValueError("constraint_spec.title exceeds 240 characters.")
    if len(spec.target_quantity) > 500:
        raise ValueError("constraint_spec.target_quantity exceeds 500 characters.")
    if len(spec.authored_by) > 64:
        raise ValueError("constraint_spec.authored_by exceeds 64 characters.")
    if len(spec.conventions) > MAX_SPEC_CONVENTIONS:
        raise ValueError(f"constraint_spec.conventions exceeds maximum of {MAX_SPEC_CONVENTIONS} entries.")
    for k, v in spec.conventions.items():
        if len(k) > 100 or len(v) > 500:
            raise ValueError("constraint_spec.conventions key/value exceeds maximum length.")
    if len(spec.expected_symbols) > MAX_SPEC_EXPECTED_SYMBOLS:
        raise ValueError(
            f"constraint_spec.expected_symbols exceeds maximum of {MAX_SPEC_EXPECTED_SYMBOLS} symbols."
        )
    for sym in spec.expected_symbols:
        if len(sym) > 64 or not _is_safe_identifier(sym):
            raise ValueError(f"Invalid expected symbol {sym!r} in constraint_spec.")
    if len(spec.symbol_assumptions) > MAX_SPEC_EXPECTED_SYMBOLS:
        raise ValueError(
            f"constraint_spec.symbol_assumptions exceeds maximum of {MAX_SPEC_EXPECTED_SYMBOLS} entries."
        )
    spec.symbol_assumptions = {
        sym: _sanitize_assumption(assump)
        for sym, assump in spec.symbol_assumptions.items()
        if len(sym) <= 64 and _is_safe_identifier(sym)
    }
    if len(spec.checks) > MAX_SPEC_CHECKS:
        raise ValueError(f"constraint_spec.checks exceeds maximum of {MAX_SPEC_CHECKS} checks.")
    for chk in spec.checks:
        name = chk.name.strip()
        if not name or len(name) > 120:
            raise ValueError("Each constraint_spec check name must be 1..120 characters.")
        if len(chk.description) > 1000:
            raise ValueError(f"Check '{name}' description exceeds 1000 characters.")
        code = chk.sympy_code.strip()
        if not code or len(code) > MAX_SPEC_CHECK_CODE_CHARS:
            raise ValueError(
                f"Check '{name}' sympy_code must be 1..{MAX_SPEC_CHECK_CODE_CHARS} characters."
            )
        validate_verification_ast(code, require_assertion=True)
    return spec


class SpecEvaluationOutcome(BaseModel):
    """Aggregated outcome of evaluating a candidate proposal against a PhysicsConstraintSpec."""

    spec_pass_rate: float = Field(ge=0.0, le=1.0)
    checks_passed: int
    checks_total: int
    required_all_passed: bool
    results: list[SpecCheckResult] = Field(default_factory=list)


def build_phase0_spec_prompt(
    problem: str,
    directives: list[str],
    papers: list[ArxivPaper],
    *,
    literature_grounding: str = "",
) -> str:
    """Build the Phase 0 prompt asking the formal theorist to author a frozen constraint spec."""
    arxiv_constraints = [f"{p.arxiv_id}: {p.constraint_text}" for p in papers]
    categories = ", ".join(sorted(_VALID_SPEC_CATEGORIES))
    assumptions = ", ".join(sorted(_ALLOWED_SYMBOL_ASSUMPTIONS))
    lit_block = f"\n{literature_grounding}\n" if literature_grounding else "\n"
    return (
        f"Problem: {problem}\n"
        f"Chair Directives: {directives}\n"
        f"arXiv Constraints: {arxiv_constraints}"
        f"{lit_block}"
        "Author a frozen Phase 0 Physics Constraint Specification in JSON before any derivations begin. "
        "Return JSON with keys:\n"
        "  - title: str\n"
        "  - conventions: dict[str, str] (metric signature, units, normalization conventions)\n"
        "  - target_quantity: str (exact physical expression proposers must derive)\n"
        "  - expected_symbols: list[str] (valid Python identifier names for free symbolic parameters)\n"
        f"  - symbol_assumptions: dict[str, str] (each value chosen from: {assumptions})\n"
        "  - checks: list[{name: str, category: str, description: str, sympy_code: str, required: bool}]\n"
        f"Valid check categories: {categories}.\n"
        "Each check's `sympy_code` will execute after a candidate's expression is bound to `RESULT_EXPR` "
        "and every symbol in `expected_symbols` is bound to a canonical SymPy Symbol with the declared assumptions. "
        "Each check MUST reference `RESULT_EXPR` and the declared symbols and contain at least one non-trivial `assert` "
        "(no tautologies like `assert x - x == 0` or `assert True`).\n"
        f"{NO_FORMAT_INSTRUCTION}"
    )


def parse_constraint_spec_payload(
    data: Any,
    *,
    authored_by: str = "",
) -> PhysicsConstraintSpec | None:
    """Safely validate untrusted LLM JSON into a frozen PhysicsConstraintSpec.

    Drops invalid, unsafe, or tautological checks without raising. Returns None if no
    valid checks survive.
    """
    if not isinstance(data, dict):
        return None

    title = str(data.get("title") or "").strip()
    target_quantity = str(data.get("target_quantity") or "").strip()

    raw_target = str(data.get("target_variable") or "RESULT_EXPR").strip()
    target_variable = raw_target if _is_safe_identifier(raw_target) else "RESULT_EXPR"

    conventions: dict[str, str] = {}
    raw_conventions = data.get("conventions")
    if isinstance(raw_conventions, dict):
        for k, v in raw_conventions.items():
            key = str(k).strip()
            val = str(v).strip()
            if key and val:
                conventions[key] = val

    expected_symbols: list[str] = []
    seen_symbols: set[str] = set()
    raw_symbols = data.get("expected_symbols")
    if isinstance(raw_symbols, list):
        for item in raw_symbols:
            if not isinstance(item, str):
                continue
            sym = item.strip()
            if sym and sym != target_variable and _is_safe_identifier(sym) and sym not in seen_symbols:
                seen_symbols.add(sym)
                expected_symbols.append(sym)

    raw_assumptions = data.get("symbol_assumptions")
    assumptions_dict = raw_assumptions if isinstance(raw_assumptions, dict) else {}
    symbol_assumptions: dict[str, str] = {
        sym: _sanitize_assumption(assumptions_dict.get(sym))
        for sym in expected_symbols
    }

    raw_checks = data.get("checks")
    if not isinstance(raw_checks, list):
        return None

    valid_checks: list[ConstraintCheckSpec] = []
    for idx, item in enumerate(raw_checks):
        if not isinstance(item, dict):
            continue
        code = item.get("sympy_code")
        if not isinstance(code, str) or not code.strip():
            continue
        code = code.strip()
        try:
            validate_verification_ast(code, require_assertion=True)
        except UnsafeVerificationCodeError:
            continue

        raw_name = str(item.get("name") or "").strip()
        name = raw_name or f"check_{idx + 1}"
        raw_cat = str(item.get("category") or "limit").strip()
        category: SpecCheckCategory = raw_cat if raw_cat in _VALID_SPEC_CATEGORIES else "limit"
        description = str(item.get("description") or "").strip()
        required = bool(item.get("required", True))

        valid_checks.append(
            ConstraintCheckSpec(
                name=name,
                category=category,
                description=description,
                sympy_code=code,
                required=required,
            )
        )

    if not valid_checks:
        return None

    return PhysicsConstraintSpec(
        title=title,
        conventions=conventions,
        target_quantity=target_quantity,
        target_variable=target_variable,
        expected_symbols=expected_symbols,
        symbol_assumptions=symbol_assumptions,
        checks=valid_checks,
        frozen=True,
        authored_by=authored_by,
    )


def _build_spec_preamble(spec: PhysicsConstraintSpec) -> str:
    """Generate an AST-safe sandbox preamble normalizing `target_variable` and `expected_symbols`."""
    target_var = spec.target_variable if _is_safe_identifier(spec.target_variable) else "RESULT_EXPR"
    safe_symbols: list[str] = []
    seen: set[str] = set()
    for sym in spec.expected_symbols:
        if sym != target_var and _is_safe_identifier(sym) and sym not in seen:
            seen.add(sym)
            safe_symbols.append(sym)

    lines: list[str] = ["import sympy as _osp", "sp = _osp"]
    if safe_symbols:
        lines.append("_oracle_syms = {")
        for sym in safe_symbols:
            assumption = _sanitize_assumption(spec.symbol_assumptions.get(sym))
            lines.append(f"    {sym!r}: _osp.Symbol({sym!r}, {assumption}),")
        lines.append("}")
    else:
        lines.append("_oracle_syms = {}")

    lines.extend(
        [
            f"_cand_raw = {target_var}",
            "if isinstance(_cand_raw, int) and not isinstance(_cand_raw, bool):",
            "    _cand_expr = _osp.Integer(_cand_raw)",
            "elif isinstance(_cand_raw, float):",
            "    _cand_expr = _osp.Float(_cand_raw)",
            "elif isinstance(_cand_raw, complex):",
            "    _cand_expr = _osp.Float(_cand_raw.real) + _osp.I * _osp.Float(_cand_raw.imag)",
            "else:",
            "    _cand_expr = _cand_raw",
            "assert isinstance(_cand_expr, _osp.Basic), 'Target variable must evaluate to a SymPy Basic or numeric value.'",
            "if isinstance(_cand_expr, _osp.Basic):",
            "    _sym_map = {",
            "        _s: _oracle_syms[_s.name]",
            "        for _s in _cand_expr.free_symbols",
            "        if _s.name in _oracle_syms",
            "    }",
            "    if _sym_map:",
            "        _cand_expr = _cand_expr.xreplace(_sym_map)",
            f"{target_var} = _cand_expr",
        ]
    )

    for sym in safe_symbols:
        lines.append(f"{sym} = _oracle_syms[{sym!r}]")

    return "\n".join(lines)


def _target_names_in_expr(target: ast.expr) -> set[str]:
    """Collect all variable names bound by an assignment target expression."""
    if isinstance(target, ast.Name):
        return {target.id}
    if isinstance(target, (ast.Tuple, ast.List)):
        names: set[str] = set()
        for elt in target.elts:
            names.update(_target_names_in_expr(elt))
        return names
    if isinstance(target, ast.Starred):
        return _target_names_in_expr(target.value)
    return set()


def _stmt_assigns_target(stmt: ast.stmt, target_name: str) -> bool:
    """Return True if a module-level statement (or control-flow block) assigns `target_name`."""
    if isinstance(stmt, ast.Assign):
        return any(target_name in _target_names_in_expr(t) for t in stmt.targets)
    if isinstance(stmt, ast.AnnAssign):
        return stmt.value is not None and target_name in _target_names_in_expr(stmt.target)
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return False
    for child in ast.iter_child_nodes(stmt):
        if isinstance(child, ast.stmt) and _stmt_assigns_target(child, target_name):
            return True
    return False


def _has_target_assignment(code: str, target_name: str) -> bool:
    """Return True if `code` parses and assigns `target_name` at module scope."""
    if not code or not code.strip():
        return False
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError:
        return False
    return any(_stmt_assigns_target(stmt, target_name) for stmt in tree.body)


class _StripAssertionsTransformer(ast.NodeTransformer):
    """Replace candidate `assert` statements with `pass` so only spec checks gate pass/fail."""

    def visit_Assert(self, node: ast.Assert) -> ast.AST:  # noqa: N802
        return ast.copy_location(ast.Pass(), node)


def _strip_candidate_assertions(code: str) -> str:
    """Return candidate code with all `ast.Assert` statements replaced by `pass`."""
    tree = ast.parse(code, mode="exec")
    transformed = _StripAssertionsTransformer().visit(tree)
    ast.fix_missing_locations(transformed)
    return ast.unparse(transformed)


def _fail_all_checks(spec: PhysicsConstraintSpec, detail: str) -> SpecEvaluationOutcome:
    results = [
        SpecCheckResult(
            name=chk.name,
            category=chk.category,
            required=chk.required,
            passed=False,
            status="FAILED",
            detail=detail,
            duration_ms=0.0,
        )
        for chk in spec.checks
    ]
    return SpecEvaluationOutcome(
        spec_pass_rate=0.0,
        checks_passed=0,
        checks_total=len(spec.checks),
        required_all_passed=all(r.passed for r in results if r.required),
        results=results,
    )


def _build_spec_extract_script(stripped_code: str, target_variable: str, marker: str) -> str:
    """Build Step-1 isolated candidate script that serializes `target_variable` to stdout."""
    marker_lit = repr(marker)
    epilogue = (
        "\n\n# --- VPI ISOLATED SPEC RESULT EXTRACTOR ---\n"
        "import sympy as _vpi_ext_sp\n"
        f"_vpi_ext_res = {target_variable}\n"
        "if isinstance(_vpi_ext_res, bool):\n"
        '    raise ValueError("Target variable cannot be bool")\n'
        "elif isinstance(_vpi_ext_res, int):\n"
        f"    print('\\n' + {marker_lit} + 'int:' + repr(int(_vpi_ext_res)))\n"
        "elif isinstance(_vpi_ext_res, float):\n"
        f"    print('\\n' + {marker_lit} + 'float:' + repr(float(_vpi_ext_res)))\n"
        "elif isinstance(_vpi_ext_res, complex):\n"
        f"    print('\\n' + {marker_lit} + 'complex:' + repr(complex(_vpi_ext_res)))\n"
        "elif isinstance(_vpi_ext_res, _vpi_ext_sp.Basic):\n"
        f"    print('\\n' + {marker_lit} + 'srepr:' + _vpi_ext_sp.srepr(_vpi_ext_res))\n"
        "elif isinstance(_vpi_ext_res, _vpi_ext_sp.MatrixBase):\n"
        f"    print('\\n' + {marker_lit} + 'srepr:' + _vpi_ext_sp.srepr(_vpi_ext_sp.ImmutableDenseMatrix(_vpi_ext_res)))\n"
        "else:\n"
        "    if repr(_vpi_ext_res) in ('True', 'False', 'np.True_', 'np.False_'):\n"
        '        raise ValueError("Target variable cannot be bool")\n'
        "    _vpi_ext_c = complex(_vpi_ext_res)\n"
        "    if _vpi_ext_c.imag == 0.0:\n"
        f"        print('\\n' + {marker_lit} + 'float:' + repr(float(_vpi_ext_c.real)))\n"
        "    else:\n"
        f"        print('\\n' + {marker_lit} + 'complex:' + repr(_vpi_ext_c))\n"
    )
    return stripped_code + epilogue


def _build_isolated_target_binding(kind: str, payload: str, target_variable: str) -> str:
    """Validate serialized Step-1 payload and build a clean Step-2 binding for `target_variable`."""
    if kind == "int":
        val_int = int(payload)
        return f"{target_variable} = {val_int!r}\n"
    if kind == "float":
        val_float = float(payload)
        if not math.isfinite(val_float):
            raise UnsafeVerificationCodeError("Candidate target value is not finite.")
        return f"{target_variable} = {val_float!r}\n"
    if kind == "complex":
        val_complex = complex(payload)
        if not (math.isfinite(val_complex.real) and math.isfinite(val_complex.imag)):
            raise UnsafeVerificationCodeError("Candidate target value is not finite.")
        return f"{target_variable} = {val_complex!r}\n"
    if kind == "srepr":
        names = _validate_srepr_expr(payload)
        top_level_names = sorted(n for n in names if n != "ExprCondPair")
        import_lines: list[str] = []
        if top_level_names:
            import_lines.append(f"from sympy import {', '.join(top_level_names)}\n")
        if "ExprCondPair" in names:
            import_lines.append("from sympy.functions.elementary.piecewise import ExprCondPair\n")
        return f"{''.join(import_lines)}{target_variable} = {payload}\n"
    raise UnsafeVerificationCodeError(f"Unsupported serialized target kind: {kind!r}")


def _unavailable_all_checks(spec: PhysicsConstraintSpec, detail: str) -> SpecEvaluationOutcome:
    results = [
        SpecCheckResult(
            name=chk.name,
            category=chk.category,
            required=chk.required,
            passed=False,
            status="UNAVAILABLE",
            detail=detail,
            duration_ms=0.0,
        )
        for chk in spec.checks
    ]
    return SpecEvaluationOutcome(
        spec_pass_rate=0.0,
        checks_passed=0,
        checks_total=len(spec.checks),
        required_all_passed=all(r.passed for r in results if r.required),
        results=results,
    )


def evaluate_proposal_against_spec(
    spec: PhysicsConstraintSpec,
    candidate_sympy_code: str,
    *,
    timeout_seconds: float | None = None,
) -> SpecEvaluationOutcome:
    """Evaluate a candidate proposal's SymPy script against every check in a frozen spec."""
    if not spec.checks:
        return SpecEvaluationOutcome(
            spec_pass_rate=1.0,
            checks_passed=0,
            checks_total=0,
            required_all_passed=True,
            results=[],
        )

    if not candidate_sympy_code or not candidate_sympy_code.strip():
        return _fail_all_checks(spec, "Candidate sympy_code is empty.")

    try:
        _reject_non_ascii_identifiers(candidate_sympy_code)
    except UnsafeVerificationCodeError as exc:
        return _fail_all_checks(spec, f"Candidate sympy_code rejected by AST sandbox: {exc}")

    try:
        ast.parse(candidate_sympy_code, mode="exec")
    except SyntaxError as exc:
        return _fail_all_checks(spec, f"Candidate sympy_code SyntaxError: {exc}")

    target_var = spec.target_variable if _is_safe_identifier(spec.target_variable) else "RESULT_EXPR"
    if not _has_target_assignment(candidate_sympy_code, target_var):
        return _fail_all_checks(
            spec,
            f"Candidate sympy_code does not assign required target variable '{target_var}'.",
        )

    try:
        validate_verification_ast(candidate_sympy_code, require_assertion=False)
    except UnsafeVerificationCodeError as exc:
        return _fail_all_checks(spec, f"Candidate sympy_code rejected by AST sandbox: {exc}")

    stripped = _strip_candidate_assertions(candidate_sympy_code)
    marker = f"__VPI_SPEC_RES_{secrets.token_hex(8)}__:"
    extract_script = _build_spec_extract_script(stripped, target_var, marker)
    extract_res = run_sympy_check(
        extract_script,
        timeout_seconds=timeout_seconds,
        require_assertion=False,
    )
    if extract_res.status == "UNAVAILABLE":
        return _unavailable_all_checks(
            spec,
            (extract_res.stderr.strip() or "Verifier sandbox unavailable during candidate extraction.")[:500],
        )
    if extract_res.status not in ("VERIFIED", "WARNING"):
        detail = (
            extract_res.stderr.strip()
            or extract_res.stdout.strip()
            or f"Candidate extraction failed with status {extract_res.status}."
        )[:500]
        return _fail_all_checks(spec, detail)

    try:
        kind, payload = _parse_extracted_result(extract_res.stdout, marker)
        isolated_binding = _build_isolated_target_binding(kind, payload, target_var)
    except (ValueError, UnsafeVerificationCodeError) as exc:
        return _fail_all_checks(spec, f"Invalid extracted '{target_var}': {exc}")

    preamble = _build_spec_preamble(spec)

    results: list[SpecCheckResult] = []
    sandbox_unavailable = False
    for check in spec.checks:
        if sandbox_unavailable:
            results.append(
                SpecCheckResult(
                    name=check.name,
                    category=check.category,
                    required=check.required,
                    passed=False,
                    status="UNAVAILABLE",
                    detail="Skipped after verifier sandbox became unavailable.",
                    duration_ms=0.0,
                )
            )
            continue
        combined = (
            isolated_binding
            + "\n# --- FROZEN CONSTRAINT SPEC CHECK ---\n"
            + preamble
            + "\n"
            + check.sympy_code
        )
        prover_res = run_sympy_check(
            combined,
            timeout_seconds=timeout_seconds,
            require_assertion=True,
        )
        passed = prover_res.status == "VERIFIED"
        if prover_res.status == "UNAVAILABLE":
            sandbox_unavailable = True
        if passed:
            detail = prover_res.stdout.strip()[:500]
        else:
            detail = (
                prover_res.stderr.strip()
                or prover_res.stdout.strip()
                or f"Spec check failed with status {prover_res.status}."
            )[:500]
        results.append(
            SpecCheckResult(
                name=check.name,
                category=check.category,
                required=check.required,
                passed=passed,
                status=prover_res.status,
                detail=detail,
                duration_ms=prover_res.duration_ms,
            )
        )

    checks_passed = sum(1 for r in results if r.passed)
    spec_pass_rate = round(checks_passed / len(spec.checks), 4)
    required_all_passed = all(r.passed for r in results if r.required)
    return SpecEvaluationOutcome(
        spec_pass_rate=spec_pass_rate,
        checks_passed=checks_passed,
        checks_total=len(spec.checks),
        required_all_passed=required_all_passed,
        results=results,
    )


async def evaluate_proposal_against_spec_async(
    spec: PhysicsConstraintSpec,
    candidate_sympy_code: str,
    *,
    timeout_seconds: float | None = None,
) -> SpecEvaluationOutcome:
    """Run `evaluate_proposal_against_spec` in a worker thread bounded by the verification semaphore."""
    sem = get_verification_semaphore()
    async with sem:
        return await asyncio.to_thread(
            evaluate_proposal_against_spec,
            spec,
            candidate_sympy_code,
            timeout_seconds=timeout_seconds,
        )
