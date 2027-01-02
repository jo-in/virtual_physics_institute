"""WS-3 Cross-Method Triangulation: orthogonal methodology tracks and mechanical agreement checks."""

from __future__ import annotations

import ast
import asyncio
import keyword
import math
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentic_science_core.schemas import (
    MethodologyTrack,
    Proposal,
    TriangulationPairResult,
    TriangulationSummary,
)
from agentic_science_sandbox.sandbox import (
    FORBIDDEN_BUILTINS,
    FORBIDDEN_NAMES,
    UnsafeVerificationCodeError,
    validate_verification_ast,
)

from vpi_physics.evals.grader import (
    _parse_extracted_result,
    _reject_non_ascii_identifiers,
    _validate_srepr_expr,
)
from vpi_physics.verifiers.suite import get_verification_semaphore
from vpi_physics.verifiers.sympy_prover import run_sympy_check

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_REL_ERR_RE = re.compile(
    r"TRIANGULATION_MAX_REL_ERR=([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|inf|nan)",
    re.IGNORECASE,
)

_ALLOWED_SYMBOL_ASSUMPTIONS: frozenset[str] = frozenset(
    {
        "positive=True",
        "real=True",
        "nonnegative=True",
        "integer=True",
    }
)
_DEFAULT_SYMBOL_ASSUMPTION = "positive=True"

_ROLE_TO_TRACK: dict[str, MethodologyTrack] = {
    "formal_theorist": "analytical_perturbative",
    "computational": "direct_numerical",
    "phenomenologist": "orthogonal_formalism",
    "scholar": "wildcard_synthesis",
    "proposer": "wildcard_synthesis",
    "repair_scholar": "wildcard_synthesis",
}

_TRACK_INSTRUCTIONS: dict[str, str] = {
    "analytical_perturbative": (
        "Methodology Track A (Analytical / Perturbative / Path-Integral): Derive the target quantity "
        "using closed-form analytical methods—such as perturbative expansions, saddle-point/path-integral "
        "evaluation, operator-product expansions, or asymptotic matching—with explicit control over "
        "expansion parameters and boundary conditions. In your `sympy_code`, assign your final expression "
        "for the target quantity to the top-level variable `RESULT_EXPR` so cross-method agreement can "
        "be tested mechanically."
    ),
    "orthogonal_formalism": (
        "Methodology Track B (Orthogonal Formalism / Symmetry / Duality): Derive the target quantity "
        "via an independent theoretical framework—such as symmetry/Ward-identity constraints, "
        "dispersion relations, effective field theory matching, or weak/strong duality—rather than "
        "repeating a direct perturbative expansion. In your `sympy_code`, assign your final expression "
        "for the target quantity to the top-level variable `RESULT_EXPR` so cross-method agreement can "
        "be tested mechanically."
    ),
    "direct_numerical": (
        "Methodology Track C (Direct Numerical Solver / Discretization): Compute or verify the target "
        "quantity using a direct numerical approach—such as `scipy` quadrature/ODE/eigenvalue solvers, "
        "`mpmath` high-precision evaluation, or finite-difference/lattice discretization—independent of "
        "symbolic perturbation theory. In your `sympy_code`, assign your final expression or numerical "
        "value for the target quantity to the top-level variable `RESULT_EXPR` so cross-method "
        "agreement can be tested mechanically."
    ),
    "wildcard_synthesis": (
        "Methodology Track D (Geometric / Holographic / Wildcard Synthesis): Derive the target quantity "
        "using a non-standard lateral route—such as geometric/topological invariants, holographic or "
        "entanglement dualities, scaling/dimensional synthesis, or solvable toy-model bridges—that "
        "cross-checks conventional derivations from an orthogonal angle. In your `sympy_code`, assign "
        "your final expression for the target quantity to the top-level variable `RESULT_EXPR` so "
        "cross-method agreement can be tested mechanically."
    ),
}


def assign_methodology_tracks(agent_roles: Mapping[str, str]) -> dict[str, MethodologyTrack]:
    """Assign each agent an orthogonal physical methodology track based on their role."""
    return {
        agent_id: _ROLE_TO_TRACK.get((role or "").strip().lower(), "wildcard_synthesis")
        for agent_id, role in agent_roles.items()
    }


def methodology_track_instruction(track: str) -> str:
    """Return a concrete prompt paragraph assigning the given methodology track and `RESULT_EXPR` contract."""
    key = (track or "").strip().lower()
    return _TRACK_INSTRUCTIONS.get(key, _TRACK_INSTRUCTIONS["wildcard_synthesis"])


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
    """Keep only allow-listed SymPy Symbol assumption kwargs, defaulting to `positive=True`."""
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


def _has_result_expr(code: str) -> bool:
    """Return True if `code` parses and assigns `RESULT_EXPR` at module scope."""
    if not code or not code.strip():
        return False
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError:
        return False
    return any(_stmt_assigns_target(stmt, "RESULT_EXPR") for stmt in tree.body)


class _StripAssertionsTransformer(ast.NodeTransformer):
    """Replace `ast.Assert` statements with `ast.Pass()`."""

    def visit_Assert(self, node: ast.Assert) -> ast.AST:  # noqa: N802
        return ast.copy_location(ast.Pass(), node)


def _strip_assertions(code: str) -> str:
    """Return Python code with all `ast.Assert` statements replaced by `pass`."""
    tree = ast.parse(code, mode="exec")
    transformed = _StripAssertionsTransformer().visit(tree)
    ast.fix_missing_locations(transformed)
    return ast.unparse(transformed)


@dataclass(frozen=True)
class _ExtractedCandidate:
    """Result of Step-1 isolated `RESULT_EXPR` extraction for a single proposal."""

    kind: str = ""
    payload: str = ""
    duration_ms: float = 0.0
    error: str | None = None


def _build_candidate_extract_script(code: str, marker: str) -> str:
    """Build Step-1 isolated candidate script that serializes `RESULT_EXPR` to stdout."""
    _reject_non_ascii_identifiers(code)
    validate_verification_ast(code, require_assertion=False)
    stripped = _strip_assertions(code)
    validate_verification_ast(stripped, require_assertion=False)
    marker_lit = repr(marker)
    epilogue = (
        "\n\n# --- VPI ISOLATED TRIANGULATION RESULT EXTRACTOR ---\n"
        "import sympy as _vpi_ext_sp\n"
        "_vpi_ext_res = RESULT_EXPR\n"
        "if isinstance(_vpi_ext_res, bool):\n"
        '    raise ValueError("RESULT_EXPR cannot be bool")\n'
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
        '        raise ValueError("RESULT_EXPR cannot be bool")\n'
        "    _vpi_ext_c = complex(_vpi_ext_res)\n"
        "    if _vpi_ext_c.imag == 0.0:\n"
        f"        print('\\n' + {marker_lit} + 'float:' + repr(float(_vpi_ext_c.real)))\n"
        "    else:\n"
        f"        print('\\n' + {marker_lit} + 'complex:' + repr(_vpi_ext_c))\n"
    )
    return stripped + epilogue


def _build_isolated_binding(kind: str, payload: str, var_name: str) -> tuple[set[str], str]:
    """Validate a serialized Step-1 payload and return `(sympy_names, assignment_line)`."""
    if kind == "int":
        val_int = int(payload)
        return set(), f"{var_name} = _osp.Integer({val_int!r})"
    if kind == "float":
        val_float = float(payload)
        if not math.isfinite(val_float):
            raise UnsafeVerificationCodeError("Candidate RESULT_EXPR is not finite.")
        return set(), f"{var_name} = _osp.Float({val_float!r})"
    if kind == "complex":
        val_complex = complex(payload)
        if not (math.isfinite(val_complex.real) and math.isfinite(val_complex.imag)):
            raise UnsafeVerificationCodeError("Candidate RESULT_EXPR is not finite.")
        if val_complex.imag == 0.0:
            return set(), f"{var_name} = _osp.Float({val_complex.real!r})"
        return (
            set(),
            f"{var_name} = _osp.Float({val_complex.real!r}) + _osp.I * _osp.Float({val_complex.imag!r})",
        )
    if kind == "srepr":
        names = _validate_srepr_expr(payload)
        return names, f"{var_name} = {payload}"
    raise UnsafeVerificationCodeError(f"Unsupported serialized RESULT_EXPR kind: {kind!r}")


def _build_isolated_pair_comparison_script(
    kind_a: str,
    payload_a: str,
    kind_b: str,
    payload_b: str,
    *,
    expected_symbols: list[str] | None = None,
    symbol_assumptions: dict[str, str] | None = None,
    rel_tol: float = 1e-4,
) -> str:
    """Build Step-3 clean sandbox script comparing two validated serialized `RESULT_EXPR` values."""
    names_a, bind_a = _build_isolated_binding(kind_a, payload_a, "_a")
    names_b, bind_b = _build_isolated_binding(kind_b, payload_b, "_b")
    all_names = names_a | names_b
    top_level_names = sorted(n for n in all_names if n != "ExprCondPair")
    import_lines: list[str] = [
        "import sympy as _osp",
        "import cmath as _ocmath",
    ]
    if top_level_names:
        import_lines.append(f"from sympy import {', '.join(top_level_names)}")
    if "ExprCondPair" in all_names:
        import_lines.append("from sympy.functions.elementary.piecewise import ExprCondPair")

    assumptions_map = symbol_assumptions or {}
    declared_names: list[str] = []
    seen_names: set[str] = set()
    for sym in list(expected_symbols or []) + list(assumptions_map.keys()):
        if isinstance(sym, str):
            cleaned = sym.strip()
            if cleaned and cleaned != "RESULT_EXPR" and _is_safe_identifier(cleaned) and cleaned not in seen_names:
                seen_names.add(cleaned)
                declared_names.append(cleaned)

    sym_lines: list[str] = ["_shared_syms = {"]
    for sym_name in declared_names:
        assumption = _sanitize_assumption(assumptions_map.get(sym_name))
        sym_lines.append(f"    {sym_name!r}: _osp.Symbol({sym_name!r}, {assumption}),")
    sym_lines.append("}")
    shared_syms_block = "\n".join(sym_lines)

    tol_val = float(rel_tol) if math.isfinite(float(rel_tol)) and float(rel_tol) > 0.0 else 1e-4

    script = "\n".join(
        [
            *import_lines,
            "",
            bind_a,
            bind_b,
            "",
            "if isinstance(_a, _osp.MatrixBase):",
            "    _a = _osp.ImmutableDenseMatrix(_a)",
            "if isinstance(_b, _osp.MatrixBase):",
            "    _b = _osp.ImmutableDenseMatrix(_b)",
            "",
            "_is_mat_a = isinstance(_a, _osp.MatrixBase)",
            "_is_mat_b = isinstance(_b, _osp.MatrixBase)",
            "",
            shared_syms_block,
            "_free_a = {_s.name for _s in _a.free_symbols} if isinstance(_a, _osp.Basic) else set()",
            "_free_b = {_s.name for _s in _b.free_symbols} if isinstance(_b, _osp.Basic) else set()",
            "_all_free_names = sorted(_free_a | _free_b)",
            "for _sname in _all_free_names:",
            "    if _sname not in _shared_syms:",
            "        _shared_syms[_sname] = _osp.Symbol(_sname, positive=True)",
            "",
            "if isinstance(_a, _osp.Basic) and _a.free_symbols:",
            "    _a = _a.xreplace({_s: _shared_syms[_s.name] for _s in _a.free_symbols if _s.name in _shared_syms})",
            "if isinstance(_b, _osp.Basic) and _b.free_symbols:",
            "    _b = _b.xreplace({_s: _shared_syms[_s.name] for _s in _b.free_symbols if _s.name in _shared_syms})",
            "",
            "_agreed = False",
            "_max_err = float('inf')",
            f"_rel_tol = {tol_val!r}",
            "_compatible = (_is_mat_a == _is_mat_b) and ((not _is_mat_a) or (_a.shape == _b.shape))",
            "",
            "if _compatible and isinstance(_a, _osp.Basic) and isinstance(_b, _osp.Basic):",
            "    try:",
            "        _sym_diff = _osp.simplify(_a - _b)",
            "        if _is_mat_a:",
            "            _is_zero = bool(_sym_diff.is_zero_matrix) or all(_osp.simplify(_e) == 0 for _e in _sym_diff)",
            "        else:",
            "            _is_zero = bool(_sym_diff == 0)",
            "        if _is_zero:",
            "            _agreed = True",
            "            _max_err = 0.0",
            "            print('TRIANGULATION_SYMBOLIC_MATCH')",
            "            print(f'TRIANGULATION_MAX_REL_ERR={_max_err:.8e}')",
            "    except (TypeError, ValueError, ZeroDivisionError, ArithmeticError, NotImplementedError):",
            "        _agreed = False",
            "",
            "if not _agreed and _compatible:",
            "    _pairs = list(zip(_a, _b)) if _is_mat_a else [(_a, _b)]",
            "    _test_points = (1.17, 2.31, 3.73)",
            "    _errs = []",
            "    _eval_ok = bool(_pairs)",
            "    if _eval_ok and _all_free_names:",
            "        for _pt in _test_points:",
            "            _subs = {",
            "                _shared_syms[_nm]: (_pt + 0.13 * _idx)",
            "                for _idx, _nm in enumerate(_all_free_names)",
            "            }",
            "            for _ea, _eb in _pairs:",
            "                try:",
            "                    _va = complex(_ea.subs(_subs).evalf()) if isinstance(_ea, _osp.Basic) else complex(_ea)",
            "                    _vb = complex(_eb.subs(_subs).evalf()) if isinstance(_eb, _osp.Basic) else complex(_eb)",
            "                except (TypeError, ValueError, ZeroDivisionError, OverflowError, ArithmeticError, NotImplementedError):",
            "                    _eval_ok = False",
            "                    break",
            "                if (",
            "                    _ocmath.isnan(_va)",
            "                    or _ocmath.isinf(_va)",
            "                    or _ocmath.isnan(_vb)",
            "                    or _ocmath.isinf(_vb)",
            "                ):",
            "                    _eval_ok = False",
            "                    break",
            "                _denom = max(abs(_va), abs(_vb), 1e-12)",
            "                _errs.append(abs(_va - _vb) / _denom)",
            "            if not _eval_ok:",
            "                break",
            "    elif _eval_ok:",
            "        for _ea, _eb in _pairs:",
            "            try:",
            "                _va = complex(_ea.evalf()) if isinstance(_ea, _osp.Basic) else complex(_ea)",
            "                _vb = complex(_eb.evalf()) if isinstance(_eb, _osp.Basic) else complex(_eb)",
            "            except (TypeError, ValueError, ZeroDivisionError, OverflowError, ArithmeticError, NotImplementedError):",
            "                _eval_ok = False",
            "                break",
            "            if (",
            "                _ocmath.isnan(_va)",
            "                or _ocmath.isinf(_va)",
            "                or _ocmath.isnan(_vb)",
            "                or _ocmath.isinf(_vb)",
            "            ):",
            "                _eval_ok = False",
            "                break",
            "            _denom = max(abs(_va), abs(_vb), 1e-12)",
            "            _errs.append(abs(_va - _vb) / _denom)",
            "    if _eval_ok and _errs:",
            "        _max_err = max(_errs)",
            "        _agreed = _max_err <= _rel_tol",
            "    else:",
            "        _max_err = float('inf')",
            "        _agreed = False",
            "    print(f'TRIANGULATION_MAX_REL_ERR={_max_err:.8e}')",
            "    if _agreed:",
            "        print('TRIANGULATION_NUMERIC_MATCH')",
            "elif not _agreed:",
            "    print(f'TRIANGULATION_MAX_REL_ERR={_max_err:.8e}')",
            "",
            "assert _agreed, f'Cross-method discrepancy: max_rel_error={_max_err}'",
        ]
    )
    return script


def _extract_candidate_result(
    code: str,
    *,
    proposal_id: str,
    timeout_seconds: float | None = None,
) -> _ExtractedCandidate:
    """Execute a single candidate script in isolation and parse its serialized `RESULT_EXPR`."""
    marker = f"__VPI_TRI_RES_{secrets.token_hex(8)}__:"
    try:
        extract_script = _build_candidate_extract_script(code, marker)
    except (UnsafeVerificationCodeError, SyntaxError) as exc:
        return _ExtractedCandidate(error=f"AST validation failed for {proposal_id}: {exc}")

    extract_res = run_sympy_check(
        extract_script,
        timeout_seconds=timeout_seconds,
        require_assertion=False,
    )
    if extract_res.status == "UNAVAILABLE":
        return _ExtractedCandidate(
            duration_ms=extract_res.duration_ms,
            error=(
                extract_res.stderr.strip()
                or extract_res.stdout.strip()
                or "Verifier sandbox unavailable during candidate extraction."
            )[:500],
        )
    if extract_res.status not in ("VERIFIED", "WARNING"):
        detail = (
            extract_res.stderr.strip()
            or extract_res.stdout.strip()
            or f"Candidate extraction failed with status {extract_res.status}."
        )[:500]
        return _ExtractedCandidate(
            duration_ms=extract_res.duration_ms,
            error=f"Proposal {proposal_id} RESULT_EXPR extraction failed: {detail}",
        )

    try:
        kind, payload = _parse_extracted_result(extract_res.stdout, marker)
    except ValueError as exc:
        return _ExtractedCandidate(
            duration_ms=extract_res.duration_ms,
            error=f"Proposal {proposal_id} invalid extracted RESULT_EXPR: {exc}",
        )

    return _ExtractedCandidate(kind=kind, payload=payload, duration_ms=extract_res.duration_ms)


def _parse_max_rel_error(text: str) -> float | None:
    """Extract a finite `TRIANGULATION_MAX_REL_ERR=...` float from prover output."""
    match = _MAX_REL_ERR_RE.search(text or "")
    if not match:
        return None
    try:
        val = float(match.group(1))
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def check_pair_agreement(
    prop_a: Proposal,
    prop_b: Proposal,
    *,
    expected_symbols: list[str] | None = None,
    symbol_assumptions: dict[str, str] | None = None,
    rel_tol: float = 1e-4,
    timeout_seconds: float | None = None,
) -> TriangulationPairResult:
    """Check whether two proposals' `RESULT_EXPR` expressions agree symbolically or numerically."""
    code_a = prop_a.verification.code or ""
    code_b = prop_b.verification.code or ""

    if not _has_result_expr(code_a):
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="skipped",
            agreed=False,
            max_rel_error=None,
            detail=f"Proposal {prop_a.proposal_id} does not assign RESULT_EXPR.",
            duration_ms=0.0,
        )

    if not _has_result_expr(code_b):
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="skipped",
            agreed=False,
            max_rel_error=None,
            detail=f"Proposal {prop_b.proposal_id} does not assign RESULT_EXPR.",
            duration_ms=0.0,
        )

    ext_a = _extract_candidate_result(
        code_a,
        proposal_id=prop_a.proposal_id,
        timeout_seconds=timeout_seconds,
    )
    if ext_a.error is not None:
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="skipped",
            agreed=False,
            max_rel_error=None,
            detail=ext_a.error[:500],
            duration_ms=ext_a.duration_ms,
        )

    ext_b = _extract_candidate_result(
        code_b,
        proposal_id=prop_b.proposal_id,
        timeout_seconds=timeout_seconds,
    )
    if ext_b.error is not None:
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="skipped",
            agreed=False,
            max_rel_error=None,
            detail=ext_b.error[:500],
            duration_ms=ext_a.duration_ms + ext_b.duration_ms,
        )

    try:
        script = _build_isolated_pair_comparison_script(
            ext_a.kind,
            ext_a.payload,
            ext_b.kind,
            ext_b.payload,
            expected_symbols=expected_symbols,
            symbol_assumptions=symbol_assumptions,
            rel_tol=rel_tol,
        )
    except (ValueError, UnsafeVerificationCodeError) as exc:
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="skipped",
            agreed=False,
            max_rel_error=None,
            detail=f"Extracted RESULT_EXPR validation failed: {exc}"[:500],
            duration_ms=ext_a.duration_ms + ext_b.duration_ms,
        )

    prover_res = run_sympy_check(
        script,
        timeout_seconds=timeout_seconds,
        require_assertion=True,
    )
    total_duration_ms = ext_a.duration_ms + ext_b.duration_ms + prover_res.duration_ms
    stdout = prover_res.stdout or ""
    stderr = prover_res.stderr or ""
    max_rel_error = _parse_max_rel_error(stdout)
    if max_rel_error is None:
        max_rel_error = _parse_max_rel_error(stderr)

    if prover_res.status == "VERIFIED" and "TRIANGULATION_SYMBOLIC_MATCH" in stdout:
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="symbolic",
            agreed=True,
            max_rel_error=0.0 if max_rel_error is None else max_rel_error,
            detail="Exact symbolic match via SymPy simplification.",
            duration_ms=total_duration_ms,
        )

    if prover_res.status == "VERIFIED" and "TRIANGULATION_NUMERIC_MATCH" in stdout:
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="numeric",
            agreed=True,
            max_rel_error=max_rel_error,
            detail=(
                f"Numerical agreement within tolerance (max_rel_error={max_rel_error:.3e})."
                if max_rel_error is not None
                else "Numerical agreement within tolerance."
            ),
            duration_ms=total_duration_ms,
        )

    if prover_res.status == "UNAVAILABLE":
        return TriangulationPairResult(
            proposal_a_id=prop_a.proposal_id,
            proposal_b_id=prop_b.proposal_id,
            track_a=prop_a.methodology_track,
            track_b=prop_b.methodology_track,
            method="skipped",
            agreed=False,
            max_rel_error=max_rel_error,
            detail=(stderr or stdout or "Verifier sandbox unavailable.")[:500],
            duration_ms=total_duration_ms,
        )

    detail = (
        stderr.strip()
        or stdout.strip()
        or f"Cross-method check failed with status {prover_res.status}."
    )[:500]
    return TriangulationPairResult(
        proposal_a_id=prop_a.proposal_id,
        proposal_b_id=prop_b.proposal_id,
        track_a=prop_a.methodology_track,
        track_b=prop_b.methodology_track,
        method="numeric",
        agreed=False,
        max_rel_error=max_rel_error,
        detail=detail,
        duration_ms=total_duration_ms,
    )


def _select_cross_track_pairs(
    proposals: list[Proposal],
    max_pairs: int,
) -> list[tuple[Proposal, Proposal]]:
    """Select up to `max_pairs` cross-track pairs from non-pruned VERIFIED proposals."""
    if max_pairs <= 0:
        return []
    eligible = [
        p
        for p in proposals
        if not p.pruned
        and p.verification.status == "VERIFIED"
        and p.verification.trust_level != "SELF_VERIFIED_WEAK"
        and p.verification.script_tests_claim is not False
    ]
    selected: list[tuple[Proposal, Proposal]] = []
    for i in range(len(eligible)):
        prop_a = eligible[i]
        track_a = (prop_a.methodology_track or "").strip()
        for j in range(i + 1, len(eligible)):
            prop_b = eligible[j]
            track_b = (prop_b.methodology_track or "").strip()
            if track_a or track_b:
                if track_a == track_b:
                    continue
            else:
                if prop_a.author_id == prop_b.author_id:
                    continue
            selected.append((prop_a, prop_b))
            if len(selected) >= max_pairs:
                return selected
    return selected


def run_triangulation(
    proposals: list[Proposal],
    *,
    expected_symbols: list[str] | None = None,
    symbol_assumptions: dict[str, str] | None = None,
    rel_tol: float = 1e-4,
    timeout_seconds: float | None = None,
    max_pairs: int = 6,
) -> TriangulationSummary:
    """Run cross-method triangulation across surviving VERIFIED proposals."""
    candidate_pairs = _select_cross_track_pairs(proposals, max_pairs=max_pairs)
    pairs: list[TriangulationPairResult] = []
    triangulated_ids: list[str] = []
    triangulated_seen: set[str] = set()
    discrepancy_pairs: list[TriangulationPairResult] = []

    for prop_a, prop_b in candidate_pairs:
        res = check_pair_agreement(
            prop_a,
            prop_b,
            expected_symbols=expected_symbols,
            symbol_assumptions=symbol_assumptions,
            rel_tol=rel_tol,
            timeout_seconds=timeout_seconds,
        )
        pairs.append(res)
        if res.agreed:
            for pid in (res.proposal_a_id, res.proposal_b_id):
                if pid not in triangulated_seen:
                    triangulated_seen.add(pid)
                    triangulated_ids.append(pid)
        elif res.method != "skipped":
            discrepancy_pairs.append(res)

    agreement_count = sum(1 for p in pairs if p.agreed)
    return TriangulationSummary(
        triangulated_proposal_ids=triangulated_ids,
        discrepancy_pairs=discrepancy_pairs,
        pairs=pairs,
        agreement_count=agreement_count,
        disagreement_count=len(discrepancy_pairs),
    )


async def run_triangulation_async(
    proposals: list[Proposal],
    *,
    expected_symbols: list[str] | None = None,
    symbol_assumptions: dict[str, str] | None = None,
    rel_tol: float = 1e-4,
    timeout_seconds: float | None = None,
    max_pairs: int = 6,
) -> TriangulationSummary:
    """Run `run_triangulation` in a worker thread bounded by the verification semaphore."""
    sem = get_verification_semaphore()
    async with sem:
        return await asyncio.to_thread(
            run_triangulation,
            proposals,
            expected_symbols=expected_symbols,
            symbol_assumptions=symbol_assumptions,
            rel_tol=rel_tol,
            timeout_seconds=timeout_seconds,
            max_pairs=max_pairs,
        )
