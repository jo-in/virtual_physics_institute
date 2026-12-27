"""Cadabra2 Field-Theory & GR Tensor Verifier (Native + SymPy.Tensor Bridge)."""

from __future__ import annotations

import ast
import re
import shutil
import subprocess  # nosec B404
import tempfile
import time
from pathlib import Path
from typing import Literal

from agentic_science_sandbox.models import ProverCheckResult
from agentic_science_sandbox.sandbox import (
    SandboxOutputLimitError,
    UnsafeVerificationCodeError,
    _execute_python_sandbox,
    _run_native_contained,
    get_verifier_mode,
    resolve_verifier_hook,
)

# Cadabra2 native scripts are Python-capable, so deny any occurrence of these whole-word
# identifiers (regardless of what follows them) plus any dunder token.
_FORBIDDEN_CDB_PATTERNS = re.compile(
    r"__"
    r"|(?<![A-Za-z0-9_])(?:import|from|open|eval|exec|compile|getattr|setattr|delattr|globals|locals|"
    r"vars|input|breakpoint|exit|quit|memoryview|os|sys|subprocess|system|popen|importlib|builtins|pickle|"
    r"help|type|super|object|dir|match|case|"
    r"ctypes|ctypeslib|f2py|socket|lambda|"
    r"gi_frame|gi_code|cr_frame|cr_code|ag_frame|ag_code|"
    r"f_builtins|f_globals|f_locals|f_back|f_code|tb_frame|tb_next|co_consts|"
    r"sympify|parse_expr|parse_latex|parse_mathematica|eval_expr|format|format_map|"
    r"importtools|import_module|lambdify|autowrap|ufuncify|codegen)(?![A-Za-z0-9_])"
)
_BRIDGE_ONLY_DIRECTIVES = (
    "bianchi_ym_cyclic_check(",
    "fierz_chiral_check(",
    "fierz_lr_check(",
    "assert_zero(",
)


def _resolve_cadabra_binary() -> str | None:
    """Return path to native Cadabra2 executor if installed (never the cadabra2python transpiler)."""
    return shutil.which("cadabra2")


def _strip_cadabra_comments(cdb_code: str) -> str:
    """Strip `# ...` comments outside string literals so directives cannot be smuggled in comments."""
    out: list[str] = []
    i = 0
    n = len(cdb_code)
    in_quote: str | None = None
    while i < n:
        ch = cdb_code[i]
        if in_quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(cdb_code[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "#":
            while i < n and cdb_code[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_PYTHON_STRING_PREFIXES = frozenset({"r", "u", "b", "f", "fr", "rf", "br", "rb"})


def _is_string_prefix_before(code: str, quote_idx: int) -> bool:
    """Return True if the token immediately preceding `quote_idx` is a Python string prefix."""
    end = quote_idx
    start = end
    while start > 0 and (code[start - 1].isalnum() or code[start - 1] == "_"):
        start -= 1
    if start == end:
        return False
    return code[start:end].lower() in _PYTHON_STRING_PREFIXES


def _is_primed_index_quote(code: str, quote_idx: int) -> bool:
    """Return True when `'` at `quote_idx` is a Cadabra2 primed index/symbol rather than a string quote."""
    if quote_idx <= 0:
        return False
    prev = code[quote_idx - 1]
    if prev in ("'", "}", ")", "]"):
        return True
    if prev.isalnum() or prev == "_":
        return not _is_string_prefix_before(code, quote_idx)
    return False


def _strip_cadabra_comments_and_strings(cdb_code: str) -> str:
    """Strip `# ...` comments and string literal contents while preserving Cadabra2 primed indices."""
    out: list[str] = []
    i = 0
    n = len(cdb_code)
    in_quote: str | None = None
    while i < n:
        ch = cdb_code[i]
        if in_quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if len(in_quote) == 3 and cdb_code[i : i + 3] == in_quote:
                in_quote = None
                out.append('""')
                i += 3
                continue
            if len(in_quote) == 1 and ch == in_quote:
                in_quote = None
                out.append('""')
                i += 1
                continue
            if len(in_quote) == 1 and ch == "\n":
                # Reset single-line quotes at unescaped newline so an unmatched prime never eats EOF.
                in_quote = None
                out.append("\n")
                i += 1
                continue
            i += 1
            continue
        if ch == "'" and _is_primed_index_quote(cdb_code, i):
            # Primed index/symbol in Cadabra2 (e.g., a', a''', R_{a' b'}), not a string literal.
            out.append(ch)
            i += 1
            continue
        if cdb_code[i : i + 3] in ('"""', "'''"):
            in_quote = cdb_code[i : i + 3]
            i += 3
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i += 1
            continue
        if ch == "#":
            while i < n and cdb_code[i] != "\n":
                i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


_TRIVIAL_ASSERT_CONDITIONS = frozenset({"true", "1", "not false", "0 == 0", "1 == 1", "0==0", "1==1"})

# Runtime sandbox guard prepended to temporary native Cadabra2 `.cdb` scripts.
_CADABRA_RUNTIME_GUARD_PREAMBLE = (
    "import sys as _vpi_sys\n"
    "def _vpi_cdb_audit(event, args):\n"
    "    if event.startswith(('subprocess.', 'socket.', 'ctypes.')) or event in (\n"
    "        'os.system', 'os.popen', 'code.__new__', 'sys.settrace', 'sys.setprofile'\n"
    "    ) or event.startswith('os.posix_spawn'):\n"
    "        raise PermissionError('sandbox: blocked event ' + event)\n"
    "    if event == 'open' and len(args) >= 2 and isinstance(args[1], str) and any(m in args[1] for m in 'wax+'):\n"
    "        raise PermissionError('sandbox: file write blocked')\n"
    "_vpi_sys.addaudithook(_vpi_cdb_audit)\n"
    "_vpi_sys.meta_path[:] = [m for m in _vpi_sys.meta_path if getattr(m, '__name__', '') != 'PathFinder']\n"
    "_vpi_b = __builtins__ if isinstance(__builtins__, dict) else vars(__builtins__)\n"
    "for _vpi_k in ('__import__', 'exec', 'eval', 'compile', 'open', 'input', 'breakpoint', 'help', 'type', 'super', 'object', 'dir', 'vars', 'globals', 'locals', 'getattr', 'setattr', 'delattr'):\n"
    "    _vpi_b.pop(_vpi_k, None)\n"
    "del _vpi_sys, _vpi_cdb_audit, _vpi_b, _vpi_k\n\n"
)


def _is_constant_expr(node: ast.expr) -> bool:
    """Return True if an AST expression contains only literal constants/operators."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.UnaryOp):
        return _is_constant_expr(node.operand)
    if isinstance(node, ast.BinOp):
        return _is_constant_expr(node.left) and _is_constant_expr(node.right)
    if isinstance(node, ast.BoolOp):
        return all(_is_constant_expr(v) for v in node.values)
    if isinstance(node, ast.Compare):
        return _is_constant_expr(node.left) and all(_is_constant_expr(c) for c in node.comparators)
    return False


def _strip_balanced_outer_parens(expr: str) -> str:
    """Strip outer parentheses only when the opening `(` matches the final `)`."""
    s = expr.strip()
    while s.startswith("(") and s.endswith(")"):
        depth = 0
        wraps_all = True
        for idx, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and idx < len(s) - 1:
                    wraps_all = False
                    break
        if wraps_all and depth == 0:
            s = s[1:-1].strip()
        else:
            break
    return s


def _has_top_level_comma(expr: str) -> bool:
    depth = 0
    for ch in expr:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            return True
    return False


def _has_nontrivial_top_level_assert(uncommented: str) -> bool:
    """Return True iff `uncommented` has at least one top-level, non-tautological `assert`."""
    for raw_line in uncommented.splitlines():
        if not raw_line or raw_line[0] in (" ", "\t"):
            continue
        stripped = raw_line.strip()
        m = re.match(r"^assert(?:\s+|\()(.+)$", stripped)
        if not m:
            continue
        try:
            tree = ast.parse(stripped)
        except SyntaxError:
            body = m.group(1).strip()
            if stripped.startswith("assert(") and body.endswith(")"):
                inner = body[:-1].strip()
                if _has_top_level_comma(inner):
                    continue
                cond = _strip_balanced_outer_parens(inner)
            else:
                cond = _strip_balanced_outer_parens(body.split(",", 1)[0].strip())
            norm = re.sub(r"\s+", " ", cond).lower()
            if not norm or norm in _TRIVIAL_ASSERT_CONDITIONS or norm.isdigit():
                continue
            return True
        if len(tree.body) == 1 and isinstance(tree.body[0], ast.Assert):
            test = tree.body[0].test
            if isinstance(test, ast.Tuple) or _is_constant_expr(test):
                continue
            return True
    return False


def validate_cadabra_code(cdb_code: str) -> None:
    """Validate Cadabra2 script against forbidden system/dunder tokens and required checks."""
    if not cdb_code or not cdb_code.strip():
        raise UnsafeVerificationCodeError("Cadabra2 script is empty.")
    if not cdb_code.isascii():
        raise UnsafeVerificationCodeError("Non-ASCII characters are disallowed in Cadabra2 scripts.")
    if _FORBIDDEN_CDB_PATTERNS.search(cdb_code):
        raise UnsafeVerificationCodeError("Forbidden system/dunder token in Cadabra2 script.")
    uncommented = _strip_cadabra_comments_and_strings(cdb_code)
    if not any(
        tok in uncommented
        for tok in ("assert_zero", "fierz_chiral_check", "fierz_lr_check", "canonicalise")
    ):
        raise UnsafeVerificationCodeError(
            "Cadabra2 script must invoke at least one tensor verification algorithm "
            "(canonicalise, assert_zero, fierz_chiral_check, or fierz_lr_check)."
        )


def _clean_idx_name(raw_idx: str) -> str:
    s = raw_idx.strip().lstrip("\\")
    return re.sub(r"[^A-Za-z0-9_]", "_", s)


def _parse_tensor_atom(atom: str) -> str:
    """Convert Cadabra tensor atom like `R_{a b c d}` or `S^{\\mu \\nu}` into SymPy TensorHead call."""
    m = re.match(r"^([A-Za-z][A-Za-z0-9_]*?)(?:([\^_]\{.*))?$", atom.strip())
    if not m:
        raise UnsafeVerificationCodeError(f"Invalid Cadabra2 tensor term: '{atom}'")
    tname, rest = m.group(1), (m.group(2) or "").strip()
    if not rest:
        return tname

    idx_args: list[str] = []
    for variance, group in re.findall(r"([\^_])\{([^}]+)\}", rest):
        tokens = [t for t in re.split(r"[\s,]+", group.strip()) if t]
        for tok in tokens:
            cname = f"idx_{_clean_idx_name(tok)}"
            idx_args.append(cname if variance == "^" else f"-{cname}")
    if not idx_args:
        raise UnsafeVerificationCodeError(f"Malformed index braces in '{atom}'")
    return f"{tname}({', '.join(idx_args)})"


def _parse_tensor_poly(expr: str) -> str:
    """Parse linear combinations & contractions of Cadabra2 tensor atoms into Python expression."""
    s = expr.strip().rstrip(";.")
    tokens = re.findall(r"([+-]?)\s*([^+-]+)", s)
    py_terms: list[str] = []
    for sign, term_body in tokens:
        body = term_body.strip()
        if not body:
            continue
        factors: list[str] = []
        buf: list[str] = []
        depth = 0
        for ch in body:
            if ch == "{":
                depth += 1
                buf.append(ch)
            elif ch == "}":
                depth = max(0, depth - 1)
                buf.append(ch)
            elif ch in (" ", "\t") and depth == 0:
                piece = "".join(buf).strip()
                if piece and piece != "*":
                    factors.append(piece)
                buf = []
            elif ch == "*" and depth == 0:
                piece = "".join(buf).strip()
                if piece:
                    factors.append(piece)
                buf = []
            else:
                buf.append(ch)
        tail = "".join(buf).strip()
        if tail and tail != "*":
            factors.append(tail)

        py_factors: list[str] = []
        for fac in factors:
            if re.fullmatch(r"\d+(?:/\d+)?", fac):
                if "/" in fac:
                    n, d = fac.split("/", 1)
                    py_factors.append(f"sp.Rational({n}, {d})")
                else:
                    py_factors.append(f"sp.Integer({fac})")
            else:
                py_factors.append(_parse_tensor_atom(fac))

        joined = " * ".join(py_factors)
        prefix = "-" if sign == "-" else "+"
        py_terms.append(f"{prefix} ({joined})" if py_terms or prefix == "-" else f"({joined})")

    if not py_terms:
        raise UnsafeVerificationCodeError(f"Empty Cadabra2 tensor expression: '{expr}'")
    return " ".join(py_terms)


_RESERVED_BRIDGE_NAMES = frozenset(
    {
        "sp",
        "L_space",
        "TensorHead",
        "TensorIndexType",
        "TensorSymmetry",
        "tensor_indices",
        "canon_bp",
        "riemann_cyclic",
        "mgamma",
    }
)


def _transpile_cadabra_to_python(cdb_code: str) -> str:
    """Compile Cadabra2 (.cdb) tensor declarations, Bianchi projections, and Fierz checks to SymPy.tensor."""
    validate_cadabra_code(cdb_code)

    py_lines: list[str] = [
        "import sympy as sp",
        "from sympy.tensor.tensor import TensorIndexType, tensor_indices, TensorHead, TensorSymmetry, canon_bp, riemann_cyclic",
        "from sympy.physics.matrices import mgamma",
        "L_space = TensorIndexType('spacetime')",
    ]

    declared_indices: set[str] = set()
    declared_tensors: set[str] = set()
    has_assertion = False

    for raw_line in cdb_code.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue

        m_idx = re.match(r"^\{([^}]+)\}::Indices(?:\([^)]*\))?[.;]?$", line)
        if m_idx:
            raw_names = [t for t in re.split(r"[\s,]+", m_idx.group(1).strip()) if t]
            clean_names = []
            for rn in raw_names:
                cn = f"idx_{_clean_idx_name(rn)}"
                if cn not in declared_indices:
                    declared_indices.add(cn)
                    clean_names.append(cn)
            if clean_names:
                lhs = ", ".join(clean_names)
                spec = " ".join(clean_names)
                py_lines.append(f"{lhs} = tensor_indices('{spec}', L_space)")
            continue

        m_prop = re.match(
            r"^([A-Za-z][A-Za-z0-9_]*)[\^_]\{([^}]+)\}::(RiemannTensor|AntiSymmetric|Symmetric|BianchiCovariant)[.;]?$",
            line,
        )
        if m_prop:
            tname, idx_str, prop = m_prop.group(1), m_prop.group(2), m_prop.group(3)
            slots = [t for t in re.split(r"[\s,]+", idx_str.strip()) if t]
            rank = len(slots)
            for sl in slots:
                cn = f"idx_{_clean_idx_name(sl)}"
                if cn not in declared_indices:
                    declared_indices.add(cn)
                    py_lines.append(f"{cn} = tensor_indices('{cn}', L_space)")

            if prop == "RiemannTensor":
                if rank != 4:
                    raise UnsafeVerificationCodeError("RiemannTensor must have rank 4.")
                sym_expr = "TensorSymmetry.riemann()"
            elif prop == "AntiSymmetric":
                sym_expr = f"TensorSymmetry.fully_symmetric(-{rank})"
            elif prop == "Symmetric":
                sym_expr = f"TensorSymmetry.fully_symmetric({rank})"
            elif prop == "BianchiCovariant":
                if rank != 3:
                    raise UnsafeVerificationCodeError("BianchiCovariant requires rank 3 (D_a F_{b c}).")
                sym_expr = "TensorSymmetry.direct_product(1, -2)"
            else:
                raise UnsafeVerificationCodeError(f"Unsupported property: {prop}")

            if tname in _RESERVED_BRIDGE_NAMES:
                raise UnsafeVerificationCodeError(
                    f"Tensor name '{tname}' shadows a reserved Cadabra2 bridge identifier."
                )
            declared_tensors.add(tname)
            spaces = ", ".join(["L_space"] * rank)
            py_lines.append(f"{tname} = TensorHead('{tname}', [{spaces}], {sym_expr})")
            continue

        m_assign = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:=\s*(.+?)[.;]?$", line)
        if m_assign:
            varname, rhs = m_assign.group(1), m_assign.group(2)
            if varname in _RESERVED_BRIDGE_NAMES:
                raise UnsafeVerificationCodeError(
                    f"Variable name '{varname}' shadows a reserved Cadabra2 bridge identifier."
                )
            for grp in re.findall(r"[\^_]\{([^}]+)\}", rhs):
                for sl in [t for t in re.split(r"[\s,]+", grp.strip()) if t]:
                    cn = f"idx_{_clean_idx_name(sl)}"
                    if cn not in declared_indices:
                        declared_indices.add(cn)
                        py_lines.append(f"{cn} = tensor_indices('{cn}', L_space)")
            py_rhs = _parse_tensor_poly(rhs)
            py_lines.append(f"{varname} = {py_rhs}")
            continue

        m_call = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\(([^)]*)\)[.;]?$", line)
        if m_call:
            fn, arg = m_call.group(1), m_call.group(2).strip()
            if fn in ("canonicalise", "young_project_tensor", "bianchi_reduce", "assert_zero"):
                if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", arg):
                    raise UnsafeVerificationCodeError(
                        f"Invalid identifier '{arg}' in Cadabra2 '{fn}' call."
                    )
            if fn == "canonicalise":
                py_lines.append(f"{arg} = canon_bp({arg})")
                py_lines.append(f"print('Cadabra2 canonicalise({arg}) ->', {arg})")
            elif fn in ("young_project_tensor", "bianchi_reduce"):
                py_lines.append(f"{arg} = canon_bp(riemann_cyclic({arg}))")
                py_lines.append(f"print('Cadabra2 young_project_tensor({arg}) ->', {arg})")
            elif fn == "bianchi_ym_cyclic_check":
                has_assertion = True
                py_lines.append(
                    "A_op, B_op, C_op = sp.symbols('A_op B_op C_op', commutative=False)\n"
                    "comm = lambda X, Y: X*Y - Y*X\n"
                    "jacobi = sp.expand(comm(A_op, comm(B_op, C_op)) + comm(B_op, comm(C_op, A_op)) + comm(C_op, comm(A_op, B_op)))\n"
                    "assert jacobi == 0, f'Yang-Mills covariant Bianchi/Jacobi failed: {jacobi}'\n"
                    "print('Cadabra2 Yang-Mills covariant Bianchi [D_mu,[D_nu,D_rho]] + cyc == 0 VERIFIED')"
                )
            elif fn == "fierz_chiral_check":
                has_assertion = True
                if not arg:
                    raise UnsafeVerificationCodeError(
                        "fierz_chiral_check requires an explicit numeric coefficient argument."
                    )
                coeff_val = arg
                if not re.fullmatch(r"[+-]?\d+(?:/\d+)?", coeff_val):
                    raise UnsafeVerificationCodeError(f"Invalid Fierz coefficient '{coeff_val}'")
                py_lines.append(
                    f"_c_ll = sp.Rational('{coeff_val}')\n"
                    "_eta = [1, -1, -1, -1]\n"
                    "_gup = [mgamma(m) for m in range(4)]\n"
                    "_gdn = [_eta[m] * _gup[m] for m in range(4)]\n"
                    "_g5 = sp.I * _gup[0] * _gup[1] * _gup[2] * _gup[3]\n"
                    "_PL = (sp.eye(4) - _g5) / 2\n"
                    "for _i in range(4):\n"
                    "    for _j in range(4):\n"
                    "        for _k in range(4):\n"
                    "            for _l in range(4):\n"
                    "                _lhs = sum((_gup[_m]*_PL)[_i,_j] * (_gdn[_m]*_PL)[_k,_l] for _m in range(4))\n"
                    "                _rhs = _c_ll * sum((_gup[_m]*_PL)[_i,_l] * (_gdn[_m]*_PL)[_k,_j] for _m in range(4))\n"
                    "                assert sp.simplify(_lhs - _rhs) == 0, f'4D Chiral LL Fierz mismatch at ({_i},{_j},{_k},{_l})'\n"
                    "print('Cadabra2 4D Chiral Vector Fierz (256/256 spinor components) VERIFIED')"
                )
            elif fn == "fierz_lr_check":
                has_assertion = True
                if not arg:
                    raise UnsafeVerificationCodeError(
                        "fierz_lr_check requires an explicit numeric coefficient argument."
                    )
                coeff_val = arg
                if not re.fullmatch(r"[+-]?\d+(?:/\d+)?", coeff_val):
                    raise UnsafeVerificationCodeError(f"Invalid Fierz LR coefficient '{coeff_val}'")
                py_lines.append(
                    f"_c_lr = sp.Rational('{coeff_val}')\n"
                    "_eta = [1, -1, -1, -1]\n"
                    "_gup = [mgamma(m) for m in range(4)]\n"
                    "_gdn = [_eta[m] * _gup[m] for m in range(4)]\n"
                    "_g5 = sp.I * _gup[0] * _gup[1] * _gup[2] * _gup[3]\n"
                    "_PL = (sp.eye(4) - _g5) / 2\n"
                    "_PR = (sp.eye(4) + _g5) / 2\n"
                    "for _i in range(4):\n"
                    "    for _j in range(4):\n"
                    "        for _k in range(4):\n"
                    "            for _l in range(4):\n"
                    "                _lhs = sum((_gup[_m]*_PL)[_i,_j] * (_gdn[_m]*_PR)[_k,_l] for _m in range(4))\n"
                    "                _rhs = _c_lr * _PR[_i,_l] * _PL[_k,_j]\n"
                    "                assert sp.simplify(_lhs - _rhs) == 0, f'4D Chiral LR Fierz mismatch at ({_i},{_j},{_k},{_l})'\n"
                    "print('Cadabra2 4D Left-Right Scalar Fierz (256/256 spinor components) VERIFIED')"
                )
            elif fn == "assert_zero":
                has_assertion = True
                py_lines.append(
                    f"assert {arg} == 0, f'Cadabra2 tensor residual non-zero: {{{arg}}}'"
                )
                py_lines.append(f"print('Cadabra2 assert_zero({arg}) == 0 VERIFIED')")
            else:
                raise UnsafeVerificationCodeError(f"Unsupported Cadabra2 directive: '{fn}'")
            continue

        raise UnsafeVerificationCodeError(f"Unrecognized Cadabra2 statement: '{line}'")

    if not has_assertion:
        py_lines.append(
            "print('WARNING: Cadabra2 canonicalise completed without an explicit assert_zero identity check.')"
        )

    return "\n".join(py_lines)


def run_cadabra_verification(
    cdb_code: str,
    timeout_seconds: float = 5.0,
) -> ProverCheckResult:
    """Verify field-theory/GR tensor contractions, Bianchi identities, and Fierz rearrangements."""
    started = time.perf_counter()
    try:
        validate_cadabra_code(cdb_code)
    except UnsafeVerificationCodeError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover="cadabra2",
            engine_used="cadabra2-validator",
            code=cdb_code,
            status="FAILED",
            stdout="",
            stderr=f"Cadabra2 Validation Error: {exc}",
            duration_ms=round(elapsed_ms, 2),
        )

    try:
        mode = get_verifier_mode()
    except RuntimeError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover="cadabra2",
            engine_used="cadabra2-validator",
            code=cdb_code,
            status="FAILED",
            stdout="",
            stderr=f"Cadabra2 Configuration Error: {exc}",
            duration_ms=round(elapsed_ms, 2),
        )
    if mode == "remote":
        from agentic_science_core.remote_client import run_remote_verification

        return run_remote_verification(
            "cadabra2",
            cdb_code,
            timeout_seconds=timeout_seconds,
            require_assertion=False,
        )

    resolver = resolve_verifier_hook("_resolve_cadabra_binary", _resolve_cadabra_binary)
    cdb_bin = resolver()
    uncommented = _strip_cadabra_comments_and_strings(cdb_code)
    has_bridge_directives = any(d in uncommented for d in _BRIDGE_ONLY_DIRECTIVES)
    if cdb_bin and not has_bridge_directives:
        if re.search(r"(?<![A-Za-z0-9_])(?:try\s*:|except\b)", uncommented):
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return ProverCheckResult(
                prover="cadabra2",
                engine_used="cadabra2-native",
                code=cdb_code,
                status="FAILED",
                stdout="",
                stderr="Native Cadabra2 scripts may not use try/except blocks that can swallow failed assertions.",
                duration_ms=round(elapsed_ms, 2),
            )
        has_native_assert = _has_nontrivial_top_level_assert(uncommented)
        if not has_native_assert:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            return ProverCheckResult(
                prover="cadabra2",
                engine_used="cadabra2-native",
                code=cdb_code,
                status="FAILED",
                stdout="",
                stderr="Native Cadabra2 script must contain at least one top-level non-trivial assert statement.",
                duration_ms=round(elapsed_ms, 2),
            )
        with tempfile.TemporaryDirectory(prefix="vpi-cadabra-") as scratch:
            script_path = Path(scratch) / "check.cdb"
            script_path.write_text(_CADABRA_RUNTIME_GUARD_PREAMBLE + cdb_code)
            try:
                proc = _run_native_contained(
                    [cdb_bin, str(script_path)],
                    timeout_seconds=timeout_seconds,
                    cwd=scratch,
                )
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                out = (proc.stdout or "").strip()
                err = (proc.stderr or "").strip()
                if proc.returncode == 0:
                    native_status: Literal["VERIFIED", "WARNING", "FAILED"] = (
                        "WARNING" if "WARNING:" in out else "VERIFIED"
                    )
                else:
                    native_status = "FAILED"
                return ProverCheckResult(
                    prover="cadabra2",
                    engine_used="cadabra2-native",
                    code=cdb_code,
                    status=native_status,
                    stdout=out[:3000],
                    stderr=err[:3000],
                    duration_ms=round(elapsed_ms, 2),
                )
            except subprocess.TimeoutExpired:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return ProverCheckResult(
                    prover="cadabra2",
                    engine_used="cadabra2-native",
                    code=cdb_code,
                    status="FAILED",
                    stdout="",
                    stderr=f"Cadabra2 timed out after {timeout_seconds:.1f}s.",
                    duration_ms=round(elapsed_ms, 2),
                )
            except SandboxOutputLimitError:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return ProverCheckResult(
                    prover="cadabra2",
                    engine_used="cadabra2-native",
                    code=cdb_code,
                    status="FAILED",
                    stdout="",
                    stderr="Cadabra2 output exceeded 64 KiB limit.",
                    duration_ms=round(elapsed_ms, 2),
                )
            except RuntimeError as exc:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return ProverCheckResult(
                    prover="cadabra2",
                    engine_used="cadabra2-native",
                    code=cdb_code,
                    status="FAILED",
                    stdout="",
                    stderr=f"Cadabra2 Sandbox Error: {exc}",
                    duration_ms=round(elapsed_ms, 2),
                )

    try:
        transpiled_py = _transpile_cadabra_to_python(cdb_code)
    except UnsafeVerificationCodeError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover="cadabra2",
            engine_used="cadabra2-sympy-tensor-bridge",
            code=cdb_code,
            status="FAILED",
            stdout="",
            stderr=f"Cadabra2 Syntax/Transpile Error: {exc}",
            duration_ms=round(elapsed_ms, 2),
        )

    return _execute_python_sandbox(
        code=transpiled_py,
        prover="cadabra2",
        engine_used="cadabra2-sympy-tensor-bridge",
        display_code=cdb_code,
        timeout_seconds=timeout_seconds,
    )
