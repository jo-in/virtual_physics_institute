"""AST validation, Python subprocess sandbox, native binary containment, and container isolation."""

from __future__ import annotations

import ast
import asyncio
import functools
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess  # nosec B404
import sys
import tempfile
import time
import tokenize
import uuid
from collections.abc import Callable, Collection
from pathlib import Path
from typing import TypeVar, cast

from .env import env_names, get_env
from .models import ProverCheckResult, SandboxProfile, VerificationStatus

logger = logging.getLogger("backend.verifier")

_T = TypeVar("_T")

DEFAULT_SYMPY_TIMEOUT_SECONDS = 15.0
DEFAULT_NUMERIC_TIMEOUT_SECONDS = 30.0
DEFAULT_LEAN_TIMEOUT_SECONDS = 45.0
DEFAULT_MAX_CONCURRENT_VERIFICATIONS = 4
VERIFICATION_QUEUE_WARN_SECONDS = 1.0

_VERIFY_SEMAPHORE: asyncio.Semaphore | None = None
_VERIFY_SEMAPHORE_LOOP: asyncio.AbstractEventLoop | None = None
_VERIFY_SEMAPHORE_LIMIT: int | None = None
_MODULE_PROBE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_NATIVE_REQUEST_DETECTORS: dict[str, Callable[[str], bool]] = {}


def get_max_concurrent_verifications() -> int:
    """Return configured max concurrent verification suites (ASC_MAX_CONCURRENT_VERIFICATIONS / VPI_MAX_CONCURRENT_VERIFICATIONS)."""
    raw = get_env("MAX_CONCURRENT_VERIFICATIONS", "")
    if not raw.strip():
        return DEFAULT_MAX_CONCURRENT_VERIFICATIONS
    try:
        parsed = int(raw.strip())
    except ValueError:
        logger.warning(
            "Invalid VPI_MAX_CONCURRENT_VERIFICATIONS=%r; using default %d",
            raw,
            DEFAULT_MAX_CONCURRENT_VERIFICATIONS,
        )
        return DEFAULT_MAX_CONCURRENT_VERIFICATIONS
    return max(1, parsed)


def reset_verification_semaphore() -> None:
    """Clear the cached verification semaphore (primarily for tests changing env config)."""
    global _VERIFY_SEMAPHORE, _VERIFY_SEMAPHORE_LOOP, _VERIFY_SEMAPHORE_LIMIT
    _VERIFY_SEMAPHORE = None
    _VERIFY_SEMAPHORE_LOOP = None
    _VERIFY_SEMAPHORE_LIMIT = None


def get_verification_semaphore() -> asyncio.Semaphore:
    """Return a loop-local bounded semaphore matching VPI_MAX_CONCURRENT_VERIFICATIONS."""
    global _VERIFY_SEMAPHORE, _VERIFY_SEMAPHORE_LOOP, _VERIFY_SEMAPHORE_LIMIT
    loop = asyncio.get_running_loop()
    limit = get_max_concurrent_verifications()
    if (
        _VERIFY_SEMAPHORE is None
        or _VERIFY_SEMAPHORE_LOOP is not loop
        or _VERIFY_SEMAPHORE_LIMIT != limit
    ):
        _VERIFY_SEMAPHORE = asyncio.Semaphore(limit)
        _VERIFY_SEMAPHORE_LOOP = loop
        _VERIFY_SEMAPHORE_LIMIT = limit
    return _VERIFY_SEMAPHORE


def _read_timeout_env(env_var: str, default: float, *, minimum: float = 1.0, maximum: float = 120.0) -> float:
    raw = get_env(env_var, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        logger.warning("Invalid %s=%r; using default %.1fs", env_var, raw, default)
        return default
    if not math.isfinite(val):
        logger.warning("Non-finite %s=%r; using default %.1fs", env_var, raw, default)
        return default
    return max(minimum, min(maximum, val))


def get_sympy_timeout_seconds() -> float:
    """Return configured SymPy/Cadabra verification timeout (VPI_SYMPY_TIMEOUT_SECONDS, default 15s)."""
    return _read_timeout_env("VPI_SYMPY_TIMEOUT_SECONDS", DEFAULT_SYMPY_TIMEOUT_SECONDS, maximum=120.0)


def get_numeric_timeout_seconds() -> float:
    """Return configured numerical scratchpad timeout (VPI_NUMERIC_TIMEOUT_SECONDS, default 30s)."""
    return _read_timeout_env("VPI_NUMERIC_TIMEOUT_SECONDS", DEFAULT_NUMERIC_TIMEOUT_SECONDS, maximum=120.0)


def get_lean_timeout_seconds() -> float:
    """Return configured Lean 4 verification timeout (VPI_LEAN_TIMEOUT_SECONDS, default 45s)."""
    return _read_timeout_env("VPI_LEAN_TIMEOUT_SECONDS", DEFAULT_LEAN_TIMEOUT_SECONDS, maximum=180.0)


ALLOWED_MODULES = {
    "sympy",
    "math",
    "cmath",
    "fractions",
    "decimal",
    "numpy",
    "scipy",
    "mpmath",
    "itertools",
    "functools",
}

FORBIDDEN_SUBMODULES = frozenset(
    {
        "scipy.io",
        "scipy.datasets",
        "numpy.f2py",
        "numpy.ctypeslib",
        "numpy.testing",
        "sympy.external",
        "sympy.external.importtools",
        "sympy.printing.preview",
        "sympy.utilities.runtests",
        "sympy.utilities.matchpy_connector",
        "sympy.testing",
        "sympy.plotting",
        "sympy.interactive",
    }
)

FORBIDDEN_BUILTINS = {
    "open",
    "exec",
    "eval",
    "compile",
    "__import__",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "memoryview",
    "exit",
    "quit",
    "SystemExit",
}

# Exception types that, when caught, can swallow a failed `assert` and let the script exit 0.
_ASSERTION_SWALLOWING_EXCEPTIONS = {"AssertionError", "Exception", "BaseException"}

# Callables / attributes that evaluate strings, touch files, load native code or reach OS modules.
# `sympify` & friends call `eval` on string arguments, so allowing them defeats the AST filter.
FORBIDDEN_NAMES = {
    "sympify",
    "parse_expr",
    "parse_latex",
    "parse_mathematica",
    "eval_expr",
    "var",
    "importtools",
    "import_module",
    "external",
    "lambdify",
    "experimental_lambdify",
    "matchpy_connector",
    "identify",
    "autowrap",
    "ufuncify",
    "codegen",
    "ctypeslib",
    "ctypes",
    "f2py",
    "load",
    "loadtxt",
    "genfromtxt",
    "fromfile",
    "fromregex",
    "save",
    "savez",
    "savez_compressed",
    "savetxt",
    "memmap",
    "tofile",
    "dump",
    "loadmat",
    "savemat",
    "whosmat",
    "mmread",
    "mmwrite",
    "mminfo",
    "hb_read",
    "hb_write",
    "wavfile",
    "netcdf_file",
    "arff",
    "loadarff",
    "fortranfile",
    "FortranFile",
    "readsav",
    "datasets",
    "os",
    "sys",
    "subprocess",
    "importlib",
    "builtins",
    "pickle",
    "system",
    "popen",
    "gi_frame",
    "gi_code",
    "cr_frame",
    "cr_code",
    "ag_frame",
    "ag_code",
    "f_back",
    "f_globals",
    "f_locals",
    "f_builtins",
    "f_code",
    "tb_frame",
    "tb_next",
    "co_consts",
    "format",
    "format_map",
}


class UnsafeVerificationCodeError(ValueError):
    """Raised when candidate verification code violates sandbox or soundness rules."""


class SandboxOutputLimitError(Exception):
    """Raised when sandbox subprocess stdout/stderr exceeds the allowed byte limit."""


class RemoteModeLocalExecutionError(Exception):
    """Raised when local subprocess execution is attempted while VPI_VERIFIER_MODE=remote."""


def resolve_verifier_hook(name: str, default: _T) -> _T:
    """Resolve an attribute from `backend.verifier` when loaded so test monkeypatches apply."""
    mod = sys.modules.get("backend.verifier")
    if mod is None:
        return default
    return cast(_T, getattr(mod, name, default))


@functools.lru_cache(maxsize=16)
def get_sandbox_python(probe_modules: tuple[str, ...] = ()) -> str:
    """Return a Python interpreter equipped with `probe_modules` (cached per module tuple)."""
    valid_modules = [m for m in probe_modules if _MODULE_PROBE_RE.fullmatch(m)]
    if not valid_modules:
        return sys.executable
    probe_expr = "; ".join(f"import {mod}" for mod in valid_modules)
    candidates = [
        sys.executable,
        "/usr/local/bin/python3",
        shutil.which("python3") or "",
    ]
    for exe in candidates:
        if not exe:
            continue
        try:
            # Argv is [interpreter, "-c", validated import probe] (bandit B603).
            probe = subprocess.run(  # nosec B603
                [exe, "-c", probe_expr],
                capture_output=True,
                timeout=3.0,
                check=False,
            )
            if probe.returncode == 0:
                return exe
        # A broken candidate interpreter just means: try the next one (bandit B112).
        except Exception:  # nosec B112
            continue
    return sys.executable


def get_sympy_python() -> str:
    """Compatibility wrapper returning a Python interpreter equipped with SymPy."""
    return get_sandbox_python(("sympy",))


def _check_ascii_identifier(ident: str | None) -> None:
    if ident and not ident.isascii():
        raise UnsafeVerificationCodeError(
            f"Non-ASCII identifier '{ident}' is disallowed in verification scripts."
        )


def _check_dotted_module_path(
    dotted: str,
    *,
    forbidden_names: Collection[str] = FORBIDDEN_NAMES,
    forbidden_submodules: Collection[str] = FORBIDDEN_SUBMODULES,
) -> None:
    """Validate every segment and prefix of a dotted module/import path."""
    _check_ascii_identifier(dotted)
    parts = [p for p in dotted.split(".") if p]
    for idx, seg in enumerate(parts):
        if seg.startswith("__"):
            raise UnsafeVerificationCodeError(f"Dunder module segment '{seg}' is disallowed.")
        if seg in forbidden_names:
            raise UnsafeVerificationCodeError(
                f"Forbidden module segment '{seg}' in '{dotted}' (string evaluation / file / OS access)."
            )
        prefix = ".".join(parts[: idx + 1])
        if prefix in forbidden_submodules:
            raise UnsafeVerificationCodeError(
                f"Disallowed submodule import '{dotted}' (file/dataset/native/external I/O blocked)."
            )


def validate_verification_ast(
    code: str,
    require_assertion: bool = False,
    *,
    profile: SandboxProfile | None = None,
) -> None:
    """Parse and validate Python verification code before subprocess execution.

    This is a lint-level pre-filter, NOT a security boundary: the real containment is the
    runtime sandbox in `_SANDBOX_RUNNER` (audit hook + rlimits + isolated cwd/env).
    """
    if not code or not code.strip():
        raise UnsafeVerificationCodeError("Verification script is empty.")

    allowed_modules = set(profile.allowed_modules) if profile is not None else set(ALLOWED_MODULES)
    # Mandatory core security blocklists are always unioned so a domain profile cannot weaken them.
    forbidden_submodules = (
        FORBIDDEN_SUBMODULES | profile.forbidden_submodules
        if profile is not None
        else FORBIDDEN_SUBMODULES
    )
    forbidden_names = (
        FORBIDDEN_NAMES | set(profile.forbidden_names)
        if profile is not None
        else FORBIDDEN_NAMES
    )

    # Reject non-ASCII identifiers before Python's parser NFKC-normalizes them (e.g. `import ｓｙｍｐｙ`).
    try:
        for tok in tokenize.generate_tokens(io.StringIO(code).readline):
            if tok.type == tokenize.NAME and not tok.string.isascii():
                raise UnsafeVerificationCodeError(
                    f"Non-ASCII identifier '{tok.string}' is disallowed in verification scripts."
                )
    except tokenize.TokenError:
        pass

    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise UnsafeVerificationCodeError(f"SyntaxError in verification script: {exc}") from exc

    scipy_aliases: set[str] = {"scipy"}
    numpy_aliases: set[str] = {"numpy"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "scipy" or alias.name.startswith("scipy."):
                    scipy_aliases.add(alias.asname or alias.name.split(".")[0])
                if alias.name == "numpy" or alias.name.startswith("numpy."):
                    numpy_aliases.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and (node.module or "") == "scipy":
            for alias in node.names:
                if alias.name == "io":
                    scipy_aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and (node.module or "") == "numpy":
            for alias in node.names:
                if alias.name == "testing":
                    numpy_aliases.add(alias.asname or alias.name)

    def _check_binding_name(ident: str | None, *, allow_safe_dunder: bool = False) -> None:
        if ident is None:
            return
        _check_ascii_identifier(ident)
        if ident.startswith("__vpi_"):
            raise UnsafeVerificationCodeError(
                f"Forbidden identifier '{ident}' in verification script."
            )
        if ident in _PROTECTED_EXCEPTION_NAMES:
            raise UnsafeVerificationCodeError(
                f"Rebinding built-in exception name '{ident}' is disallowed in verification scripts."
            )
        is_safe_dunder = (
            allow_safe_dunder
            and ident in _SAFE_CLASS_DUNDER_DEFS
            and ident not in _FORBIDDEN_DUNDER_DEFS
        )
        if ident in FORBIDDEN_BUILTINS or ident in forbidden_names or (
            ident.startswith("__") and not is_safe_dunder
        ):
            raise UnsafeVerificationCodeError(
                f"Forbidden identifier '{ident}' in verification script."
            )

    def _reject_finally_jumps(stmts: list[ast.stmt]) -> None:
        stack: list[ast.AST] = list(stmts)
        while stack:
            cur = stack.pop()
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(cur, (ast.Return, ast.Break, ast.Continue)):
                raise UnsafeVerificationCodeError(
                    "Control-flow jump (return/break/continue) inside a finally block is disallowed."
                )
            stack.extend(ast.iter_child_nodes(cur))

    class_method_nodes: set[ast.AST] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for stmt in node.body:
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    class_method_nodes.add(stmt)

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _check_ascii_identifier(node.name)
            if node.name in _FORBIDDEN_DUNDER_DEFS:
                raise UnsafeVerificationCodeError(
                    f"Dunder method definition '{node.name}' is disallowed in verification scripts."
                )
            _check_binding_name(node.name, allow_safe_dunder=(node in class_method_nodes))
        elif isinstance(node, ast.ClassDef):
            _check_binding_name(node.name)
        elif isinstance(node, ast.arg):
            _check_binding_name(node.arg)
        elif isinstance(node, ast.keyword):
            _check_ascii_identifier(node.arg)
        elif isinstance(node, ast.Try) or (
            hasattr(ast, "TryStar") and isinstance(node, ast.TryStar)
        ):
            if node.finalbody:
                _reject_finally_jumps(node.finalbody)
        elif isinstance(node, ast.MatchClass):
            raise UnsafeVerificationCodeError(
                "Structural class pattern matching (MatchClass) is disallowed in verification scripts."
            )
        elif isinstance(node, ast.MatchAs):
            _check_binding_name(node.name)
        elif isinstance(node, ast.MatchStar):
            _check_binding_name(node.name)
        elif isinstance(node, ast.MatchMapping):
            _check_binding_name(node.rest)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                _check_ascii_identifier(alias.name)
                _check_binding_name(alias.asname)
                root = alias.name.split(".")[0]
                if root not in allowed_modules:
                    raise UnsafeVerificationCodeError(
                        f"Disallowed import '{alias.name}'. Allowed modules: {sorted(allowed_modules)}"
                    )
                _check_dotted_module_path(
                    alias.name,
                    forbidden_names=forbidden_names,
                    forbidden_submodules=forbidden_submodules,
                )
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                raise UnsafeVerificationCodeError("Relative imports are disallowed.")
            mod_name = node.module or ""
            _check_ascii_identifier(mod_name)
            root = mod_name.split(".")[0]
            if root not in allowed_modules:
                raise UnsafeVerificationCodeError(
                    f"Disallowed import from '{node.module}'. Allowed modules: {sorted(allowed_modules)}"
                )
            _check_dotted_module_path(
                mod_name,
                forbidden_names=forbidden_names,
                forbidden_submodules=forbidden_submodules,
            )
            for alias in node.names:
                _check_ascii_identifier(alias.name)
                _check_binding_name(alias.asname)
                if alias.asname is None and alias.name != "*":
                    _check_binding_name(alias.name)
                qualified = f"{mod_name}.{alias.name}" if mod_name else alias.name
                _check_dotted_module_path(
                    qualified,
                    forbidden_names=forbidden_names,
                    forbidden_submodules=forbidden_submodules,
                )
        elif isinstance(node, ast.Attribute):
            _check_ascii_identifier(node.attr)
            if node.attr.startswith("__"):
                raise UnsafeVerificationCodeError(
                    f"Dunder attribute access '{node.attr}' is disallowed."
                )
            if (
                node.attr in forbidden_names
                or (
                    node.attr == "io"
                    and isinstance(node.value, ast.Name)
                    and node.value.id in scipy_aliases
                )
                or (
                    node.attr == "testing"
                    and isinstance(node.value, ast.Name)
                    and node.value.id in numpy_aliases
                )
            ):
                raise UnsafeVerificationCodeError(
                    f"Forbidden attribute '{node.attr}' (string evaluation / file / OS access)."
                )
        elif isinstance(node, ast.ExceptHandler):
            _check_binding_name(node.name)
            if _handler_swallows_assertions(node):
                raise UnsafeVerificationCodeError(
                    "Exception handlers that can catch AssertionError (bare `except`, `Exception`, "
                    "`BaseException`, `AssertionError`) are disallowed: they can hide a failed assertion."
                )
        elif isinstance(node, ast.Name):
            _check_ascii_identifier(node.id)
            if isinstance(node.ctx, ast.Store) and node.id in _PROTECTED_EXCEPTION_NAMES:
                raise UnsafeVerificationCodeError(
                    f"Rebinding built-in exception name '{node.id}' is disallowed in verification scripts."
                )
            if (
                node.id in FORBIDDEN_BUILTINS
                or node.id in forbidden_names
                or node.id.startswith("__")
            ):
                raise UnsafeVerificationCodeError(
                    f"Forbidden identifier '{node.id}' in verification script."
                )

    if require_assertion and not _has_meaningful_assertion(tree):
        raise UnsafeVerificationCodeError(
            "Verification script must contain at least one non-trivial `assert` "
            "(a script that asserts nothing proves nothing)."
        )


_ALLOWED_EXCEPT_NAMES = frozenset(
    {
        "ValueError",
        "TypeError",
        "ZeroDivisionError",
        "ArithmeticError",
        "OverflowError",
        "FloatingPointError",
        "KeyError",
        "IndexError",
        "AttributeError",
        "StopIteration",
        "NotImplementedError",
        "RuntimeError",
        "RecursionError",
    }
)
_PROTECTED_EXCEPTION_NAMES = _ALLOWED_EXCEPT_NAMES | frozenset(
    {"AssertionError", "Exception", "BaseException"}
)
_FORBIDDEN_DUNDER_DEFS = frozenset(
    {
        "__exit__",
        "__aexit__",
        "__del__",
        "__getattr__",
        "__getattribute__",
        "__setattr__",
        "__delattr__",
        "__init_subclass__",
        "__set_name__",
        "__reduce__",
        "__reduce_ex__",
        "__class_getitem__",
    }
)
_SAFE_CLASS_DUNDER_DEFS = frozenset(
    {
        "__init__",
        "__repr__",
        "__str__",
        "__eq__",
        "__ne__",
        "__lt__",
        "__le__",
        "__gt__",
        "__ge__",
        "__hash__",
        "__bool__",
        "__len__",
        "__iter__",
        "__next__",
        "__getitem__",
        "__setitem__",
        "__delitem__",
        "__contains__",
        "__call__",
        "__add__",
        "__radd__",
        "__sub__",
        "__rsub__",
        "__mul__",
        "__rmul__",
        "__truediv__",
        "__rtruediv__",
        "__floordiv__",
        "__rfloordiv__",
        "__mod__",
        "__rmod__",
        "__pow__",
        "__rpow__",
        "__matmul__",
        "__rmatmul__",
        "__neg__",
        "__pos__",
        "__abs__",
        "__invert__",
        "__complex__",
        "__int__",
        "__float__",
        "__index__",
        "__round__",
    }
)


def _handler_swallows_assertions(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    if not caught:
        return True
    for exc in caught:
        if not isinstance(exc, ast.Name) or exc.id not in _ALLOWED_EXCEPT_NAMES:
            return True
    return False


_SIMPLIFIER_CALLS = frozenset(
    {
        "simplify",
        "expand",
        "factor",
        "trigsimp",
        "nsimplify",
        "cancel",
        "ratsimp",
        "radsimp",
        "powsimp",
        "together",
        "apart",
        "abs",
    }
)


def _call_func_name(node: ast.Call) -> str:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return ""


def _is_const_falsy(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return not bool(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        if isinstance(node.operand, ast.Constant):
            return bool(node.operand.value)
    return False


def _is_const_truthy(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return _is_const_falsy(node.operand)
    return False


def _is_numeric_literal(node: ast.expr, target: int) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value == target
    if isinstance(node, ast.Call) and _call_func_name(node) in {"Integer", "Rational", "Float", "Number"}:
        if len(node.args) == 1 and isinstance(node.args[0], ast.Constant):
            val = node.args[0].value
            return isinstance(val, (int, float)) and not isinstance(val, bool) and val == target
    if isinstance(node, ast.Attribute):
        if target == 0 and node.attr == "Zero":
            return True
        if target == 1 and node.attr == "One":
            return True
    return False


def _unwrap_simplifier(node: ast.expr) -> ast.expr:
    cur = node
    while isinstance(cur, ast.Call) and _call_func_name(cur) in _SIMPLIFIER_CALLS and len(cur.args) == 1:
        cur = cur.args[0]
    return cur


def _is_self_difference(node: ast.expr) -> bool:
    inner = _unwrap_simplifier(node)
    return (
        isinstance(inner, ast.BinOp)
        and isinstance(inner.op, ast.Sub)
        and ast.dump(inner.left) == ast.dump(inner.right)
    )


def _is_self_quotient(node: ast.expr) -> bool:
    inner = _unwrap_simplifier(node)
    return (
        isinstance(inner, ast.BinOp)
        and isinstance(inner.op, ast.Div)
        and ast.dump(inner.left) == ast.dump(inner.right)
    )


def _is_trivial_assert_test(test: ast.expr) -> bool:
    """True for syntactic tautologies that cannot meaningfully falsify a derivation."""
    if isinstance(test, ast.Constant) or _is_const_truthy(test):
        return True

    if isinstance(test, ast.BoolOp):
        if isinstance(test.op, ast.Or):
            return any(_is_trivial_assert_test(v) for v in test.values)
        if isinstance(test.op, ast.And):
            return all(_is_trivial_assert_test(v) for v in test.values)

    if isinstance(test, ast.Call) and _call_func_name(test) == "Eq" and len(test.args) == 2:
        if ast.dump(test.args[0]) == ast.dump(test.args[1]):
            return True

    if isinstance(test, ast.Compare) and test.ops and len(test.ops) == len(test.comparators):
        operands = [test.left, *test.comparators]
        all_reflexive = True
        for left, op, right in zip(operands, test.ops, operands[1:], strict=False):
            if not (
                isinstance(op, (ast.Eq, ast.LtE, ast.GtE, ast.Is))
                and ast.dump(left) == ast.dump(right)
            ):
                all_reflexive = False
                break
        if all_reflexive:
            return True

        if len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq):
            lhs, rhs = test.left, test.comparators[0]
            if (_is_self_difference(lhs) and _is_numeric_literal(rhs, 0)) or (
                _is_self_difference(rhs) and _is_numeric_literal(lhs, 0)
            ):
                return True
            if (_is_self_quotient(lhs) and _is_numeric_literal(rhs, 1)) or (
                _is_self_quotient(rhs) and _is_numeric_literal(lhs, 1)
            ):
                return True

    return False


def _is_empty_iterable_literal(node: ast.expr) -> bool:
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return len(node.elts) == 0
    if isinstance(node, ast.Dict):
        return len(node.keys) == 0
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return len(node.value) == 0
    return False


def _iter_reachable_assertions(stmts: list[ast.stmt]) -> list[ast.Assert]:
    """Return `assert` nodes reachable from module-level execution (skipping def bodies & dead branches)."""
    found: list[ast.Assert] = []
    for stmt in stmts:
        if isinstance(stmt, ast.Assert):
            found.append(stmt)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            # Function definitions are not executed unless called; ignore hidden asserts inside them.
            continue
        elif isinstance(stmt, ast.If):
            if not _is_const_falsy(stmt.test):
                found.extend(_iter_reachable_assertions(stmt.body))
            if not _is_const_truthy(stmt.test):
                found.extend(_iter_reachable_assertions(stmt.orelse))
        elif isinstance(stmt, ast.While):
            if not _is_const_falsy(stmt.test):
                found.extend(_iter_reachable_assertions(stmt.body))
            found.extend(_iter_reachable_assertions(stmt.orelse))
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            if not _is_empty_iterable_literal(stmt.iter):
                found.extend(_iter_reachable_assertions(stmt.body))
            found.extend(_iter_reachable_assertions(stmt.orelse))
        elif isinstance(stmt, ast.Try) or (
            hasattr(ast, "TryStar") and isinstance(stmt, ast.TryStar)
        ):
            found.extend(_iter_reachable_assertions(stmt.body))
            found.extend(_iter_reachable_assertions(stmt.orelse))
            found.extend(_iter_reachable_assertions(stmt.finalbody))
        elif isinstance(stmt, (ast.With, ast.AsyncWith, ast.ClassDef)):
            found.extend(_iter_reachable_assertions(stmt.body))
    return found


def _has_meaningful_assertion(tree: ast.AST) -> bool:
    """True if the script has a reachable `assert` that is not a syntactic tautology."""
    stmts = tree.body if isinstance(tree, ast.Module) else []
    for node in _iter_reachable_assertions(stmts):
        if not _is_trivial_assert_test(node.test):
            return True
    return False


def count_meaningful_assertions(code: str) -> int:
    """Count reachable, non-tautological `assert` statements in `code` (0 on parse error)."""
    if not code or not code.strip():
        return 0
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError:
        return 0
    return sum(
        1 for node in _iter_reachable_assertions(tree.body) if not _is_trivial_assert_test(node.test)
    )


# Runs inside the child interpreter (`python -I -B -c RUNNER <cpu_s> <mem_bytes>`), reading the
# already AST-validated script from stdin.
_SANDBOX_RUNNER = r'''
import ast, os, re, sys, traceback, unicodedata

try:
    import resource
    _cpu, _mem = int(sys.argv[1]), int(sys.argv[2])
    for _which, _val in (
        (resource.RLIMIT_CPU, _cpu),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_CORE, 0),
    ):
        try:
            resource.setrlimit(_which, (_val, _val))
        except (ValueError, OSError):
            pass
    if sys.platform.startswith("linux"):
        try:
            resource.setrlimit(resource.RLIMIT_AS, (_mem, _mem))
        except (ValueError, OSError):
            pass
except ImportError:
    pass

_code = sys.stdin.read()

_ALLOWED_READ = {os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix)}
_ALLOWED_READ |= {os.path.realpath(p) for p in sys.path if p and os.path.isabs(p)}
_ALLOWED_READ = tuple(sorted(_ALLOWED_READ))
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
_BLOCKED_EVENTS = frozenset({
    "os.system", "os.startfile", "os.kill", "os.killpg", "os.remove", "os.rename", "os.rmdir",
    "os.mkdir", "os.chmod", "os.chown", "os.chdir", "os.chroot", "os.link", "os.symlink",
    "os.truncate", "os.utime", "os.mkfifo", "os.mknod", "os.setuid", "os.setgid", "os.putenv",
    "os.unsetenv", "os.fork", "os.forkpty", "os.add_dll_directory",
    "pty.spawn", "webbrowser.open", "shutil.rmtree", "shutil.copyfile", "shutil.copytree",
    "shutil.move", "shutil.make_archive", "shutil.unpack_archive", "shutil.chown",
    "code.__new__", "sys.settrace", "sys.setprofile",
    "gc.get_objects", "gc.get_referrers", "gc.get_referents",
    "signal.pthread_kill", "fcntl.fcntl", "fcntl.ioctl",
})
_BLOCKED_PREFIXES = (
    "subprocess.", "socket.", "os.exec", "os.spawn", "os.posix_spawn", "urllib.", "http.client.", "smtplib.",
    "ftplib.", "telnetlib.", "ssl.", "mmap.", "winreg.", "sys.monitoring.",
)


def _setup_sandbox():
    _os = os
    _sys = sys
    _ast = ast
    _unicodedata = unicodedata
    _traceback = traceback
    _getframe = sys._getframe
    _sys_exit = sys.exit
    _allowed_read = _ALLOWED_READ
    _blocked_events = _BLOCKED_EVENTS
    _blocked_prefixes = _BLOCKED_PREFIXES
    _write_flags = _WRITE_FLAGS
    _allowed_roots = frozenset({"sympy", "math", "cmath", "fractions", "decimal", "numpy", "scipy", "mpmath", "itertools", "functools"})
    _forbidden_submodules = frozenset({
        "scipy.io", "scipy.datasets", "numpy.f2py", "numpy.ctypeslib", "numpy.testing",
        "sympy.external", "sympy.external.importtools",
        "sympy.printing.preview", "sympy.utilities.runtests", "sympy.utilities.matchpy_connector",
        "sympy.testing", "sympy.plotting", "sympy.interactive",
    })
    _always_blocked_submodules = frozenset({
        "scipy.io", "scipy.datasets", "sympy.utilities.runtests",
        "sympy.utilities.matchpy_connector", "sympy.testing",
        "sympy.plotting.experimental_lambdify",
    })
    if len(_sys.argv) > 4 and _sys.argv[4]:
        import json as _json
        _profile_cfg = _json.loads(_sys.argv[4])
        if isinstance(_profile_cfg, dict):
            if isinstance(_profile_cfg.get("allowed"), list):
                _allowed_roots = frozenset(str(x) for x in _profile_cfg["allowed"])
            if isinstance(_profile_cfg.get("forbidden"), list):
                _forbidden_submodules = frozenset(str(x) for x in _profile_cfg["forbidden"])
            if isinstance(_profile_cfg.get("extra_always_blocked"), list):
                _always_blocked_submodules = _always_blocked_submodules | frozenset(
                    str(x) for x in _profile_cfg["extra_always_blocked"]
                )
    _lazy_loader_suffixes = (
        "scipy/__init__.py", "scipy\\__init__.py",
        "numpy/__init__.py", "numpy\\__init__.py",
        "sympy/__init__.py", "sympy\\__init__.py",
    )
    _raw_builtins = __builtins__ if isinstance(__builtins__, dict) else __builtins__.__dict__
    _orig_import = _raw_builtins.get("__import__")
    _sympy_guard_state = {"installed": False}
    _in_user_exec = [False]

    def _under_allowed(path):
        try:
            real = _os.path.realpath(_os.fsdecode(path))
        except Exception:
            return False
        return any(real == a or real.startswith(a + _os.sep) for a in _allowed_read) or real == _os.devnull

    def _is_untrusted_frame(fname):
        if not fname or fname in ("<verification>", "<string-eval>", "<string>"):
            return True
        if fname.startswith("<frozen "):
            return False
        return not _under_allowed(fname)

    def _is_scipy_clone_module_frame(frame):
        if frame is None or (frame.f_code.co_filename or "") != "<string>":
            return False
        parent = frame.f_back
        if parent is None:
            return False
        pfile = (parent.f_code.co_filename or "").replace("\\", "/")
        return parent.f_code.co_name == "clone_module" and pfile.endswith("array_api_compat/_internal.py")

    def _caller_is_untrusted():
        try:
            frame = _getframe(2)
        except ValueError:
            return False
        while frame is not None:
            fname = frame.f_code.co_filename or ""
            if (
                "importlib" in fname
                or frame.f_code.co_name in ("find_spec", "_audit", "_safe_import", "_guarded_getattr")
            ):
                frame = frame.f_back
                continue
            if _is_scipy_clone_module_frame(frame):
                return False
            return _is_untrusted_frame(fname)
        return False

    def _audit(event, args):
        if event in _blocked_events or event.startswith(_blocked_prefixes):
            raise PermissionError("sandbox: blocked audit event " + event)
        if event == "import" and _in_user_exec[0] and args and isinstance(args[0], str):
            norm = _unicodedata.normalize("NFKC", args[0])
            if any(norm == bad or norm.startswith(bad + ".") for bad in _always_blocked_submodules):
                raise PermissionError(f"sandbox: submodule import '{args[0]}' is blocked")
            if _caller_is_untrusted():
                root = norm.split(".")[0]
                if root not in _allowed_roots:
                    raise PermissionError(f"sandbox: import of '{args[0]}' is blocked")
                if any(norm == bad or norm.startswith(bad + ".") for bad in _forbidden_submodules):
                    raise PermissionError(f"sandbox: submodule import '{args[0]}' is blocked")
        elif event == "ctypes.dlopen":
            if args and args[0] is not None:
                raise PermissionError("sandbox: native library loading is blocked")
        elif event.startswith("ctypes."):
            raise PermissionError("sandbox: blocked audit event " + event)
        elif event == "open":
            path = args[0]
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 and isinstance(args[2], int) else 0
            if isinstance(path, int):
                return
            if flags & _write_flags or (isinstance(mode, str) and any(c in mode for c in "wax+")):
                raise PermissionError("sandbox: file writes are blocked")
            if not _under_allowed(path):
                raise PermissionError("sandbox: file reads outside the interpreter paths are blocked")
        elif event in ("os.listdir", "os.scandir"):
            path = args[0] if args else None
            if isinstance(path, (str, bytes, _os.PathLike)) and not _under_allowed(path):
                raise PermissionError("sandbox: directory listing outside the interpreter paths is blocked")

    class _SandboxMetaPathFinder:
        def find_spec(self, fullname, path=None, target=None):
            if not _in_user_exec[0]:
                return None
            norm = _unicodedata.normalize("NFKC", fullname)
            if any(norm == bad or norm.startswith(bad + ".") for bad in _always_blocked_submodules):
                raise PermissionError(f"sandbox: submodule import '{fullname}' is blocked")
            try:
                frame = _getframe(1)
            except ValueError:
                frame = None
            while frame is not None:
                fname = frame.f_code.co_filename or ""
                if (
                    "importlib" in fname
                    or (fname.endswith(_lazy_loader_suffixes) and frame.f_code.co_name == "__getattr__")
                    or frame.f_code.co_name in ("find_spec", "_guarded_getattr")
                ):
                    frame = frame.f_back
                    continue
                if _is_scipy_clone_module_frame(frame):
                    break
                if _is_untrusted_frame(fname):
                    root = norm.split(".")[0]
                    if root not in _allowed_roots:
                        raise PermissionError(f"sandbox: import of '{fullname}' is blocked")
                    if any(norm == bad or norm.startswith(bad + ".") for bad in _forbidden_submodules):
                        raise PermissionError(f"sandbox: submodule import '{fullname}' is blocked")
                break
            return None

    _sys.addaudithook(_audit)
    _sys.meta_path.insert(0, _SandboxMetaPathFinder())
    _sys.dont_write_bytecode = True

    def _setup_sympy_eval_guard(_sp, _sp_parser, _restricted_builtins):
        _deny_names = frozenset({
            "lambdify", "parse_expr", "sympify", "S", "var", "preview",
            "init_session", "init_printing", "print_gtk", "pager_print",
            "test", "doctest",
        })
        _safe_globals = {}
        for _k in getattr(_sp, "__all__", []):
            _v = getattr(_sp, _k, None)
            if _v is None:
                continue
            if type(_v).__name__ == "module":
                continue
            _m = getattr(_v, "__module__", "") or ""
            if not _m.startswith("sympy"):
                continue
            if _k in _deny_names or _k.startswith("plot"):
                continue
            _safe_globals[_k] = _v
        if hasattr(_sp, "Max"):
            _safe_globals["max"] = _sp.Max
        if hasattr(_sp, "Min"):
            _safe_globals["min"] = _sp.Min
        for _b in ("abs", "pow", "round"):
            if _b in _restricted_builtins:
                _safe_globals[_b] = _restricted_builtins[_b]
        _safe_globals["__builtins__"] = {}

        def _validate_eval_ast(node, safe_locals):
            if isinstance(node, _ast.Expression):
                _validate_eval_ast(node.body, safe_locals)
                return
            if isinstance(node, _ast.Constant):
                if isinstance(node.value, str) and len(node.value) > 1000:
                    raise PermissionError("sandbox: string constant too long in sympify expression")
                if isinstance(node.value, (int, float, complex, str, bool, type(None))):
                    return
                raise PermissionError("sandbox: forbidden constant type in expression")
            if isinstance(node, _ast.Name):
                if node.id.startswith("_") or (node.id not in _safe_globals and node.id not in safe_locals):
                    raise PermissionError("sandbox: forbidden name in expression: " + node.id)
                return
            if isinstance(node, _ast.BinOp):
                if not isinstance(node.op, (_ast.Add, _ast.Sub, _ast.Mult, _ast.Div, _ast.FloorDiv, _ast.Mod, _ast.Pow)):
                    raise PermissionError("sandbox: forbidden binop in expression")
                _validate_eval_ast(node.left, safe_locals)
                _validate_eval_ast(node.right, safe_locals)
                return
            if isinstance(node, _ast.UnaryOp):
                if not isinstance(node.op, (_ast.USub, _ast.UAdd, _ast.Not)):
                    raise PermissionError("sandbox: forbidden unary op in expression")
                _validate_eval_ast(node.operand, safe_locals)
                return
            if isinstance(node, _ast.BoolOp):
                for val in node.values:
                    _validate_eval_ast(val, safe_locals)
                return
            if isinstance(node, _ast.Compare):
                if not all(isinstance(op, (_ast.Eq, _ast.NotEq, _ast.Lt, _ast.LtE, _ast.Gt, _ast.GtE)) for op in node.ops):
                    raise PermissionError("sandbox: forbidden comparison op in expression")
                _validate_eval_ast(node.left, safe_locals)
                for comp in node.comparators:
                    _validate_eval_ast(comp, safe_locals)
                return
            if isinstance(node, (_ast.Tuple, _ast.List)):
                if not isinstance(node.ctx, _ast.Load):
                    raise PermissionError("sandbox: non-load context in expression")
                for elt in node.elts:
                    _validate_eval_ast(elt, safe_locals)
                return
            if isinstance(node, _ast.Call):
                if isinstance(node.func, _ast.Name):
                    if node.func.id.startswith("_") or (node.func.id not in _safe_globals and node.func.id not in safe_locals):
                        raise PermissionError("sandbox: forbidden call target in expression: " + node.func.id)
                elif (isinstance(node.func, _ast.Call) and
                      isinstance(node.func.func, _ast.Name) and node.func.func.id == "Function" and
                      len(node.func.args) == 1 and isinstance(node.func.args[0], _ast.Constant) and
                      isinstance(node.func.args[0].value, str) and not node.func.args[0].value.startswith("_") and
                      not node.func.keywords):
                    pass
                else:
                    raise PermissionError("sandbox: forbidden call target in expression")
                for arg in node.args:
                    if isinstance(arg, _ast.Starred):
                        raise PermissionError("sandbox: starred arguments forbidden in expression")
                    _validate_eval_ast(arg, safe_locals)
                for kw in node.keywords:
                    if kw.arg is None or kw.arg.startswith("_"):
                        raise PermissionError("sandbox: **kwargs or forbidden kwarg in expression")
                    _validate_eval_ast(kw.value, safe_locals)
                return
            raise PermissionError(f"sandbox: forbidden AST node in eval expression: {type(node).__name__}")

        def _guarded_eval_expr(code, local_dict, global_dict):
            expr_str = code if isinstance(code, str) else ""
            try:
                parsed = _ast.parse(expr_str, mode="eval")
            except Exception as _e:
                raise PermissionError(f"sandbox: invalid expression syntax: {_e}")
            safe_locals = {}
            if local_dict:
                for k, v in local_dict.items():
                    if isinstance(k, str) and not k.startswith("_"):
                        if isinstance(v, (int, float, complex, str)):
                            safe_locals[k] = v
                        else:
                            m = getattr(type(v), "__module__", "") or ""
                            if m.startswith("sympy") or m.startswith("mpmath"):
                                safe_locals[k] = v
            _validate_eval_ast(parsed, safe_locals)
            eval_globals = dict(_safe_globals)
            return eval(compile(parsed, "<string-eval>", "eval"), eval_globals, safe_locals)

        _sp_parser.eval_expr = _guarded_eval_expr

        def _blocked_sympy_helper(*_a, **_kw):
            raise PermissionError("sandbox: blocked sympy helper")

        for _mod_name, _attrs in (
            ("sympy", ("preview", "init_session", "init_printing", "test", "doctest")),
            ("sympy.printing", ("preview",)),
            ("sympy.printing.preview", ("preview",)),
            ("sympy.interactive", ("init_session", "init_printing")),
            ("sympy.interactive.session", ("init_session",)),
            ("sympy.interactive.printing", ("init_printing", "preview")),
        ):
            _mobj = _sys.modules.get(_mod_name)
            if _mobj is not None:
                for _attr in _attrs:
                    if hasattr(_mobj, _attr):
                        try:
                            setattr(_mobj, _attr, _blocked_sympy_helper)
                        except Exception:
                            pass

    _guarded_root_attrs = {
        "numpy": frozenset({"testing", "ctypeslib", "f2py"}),
        "scipy": frozenset({"io", "datasets"}),
    }
    _orig_mod_getattrs = {}

    def _blocked_mpmath_identify(*_a, **_kw):
        raise PermissionError("sandbox: mpmath.identify is blocked")

    def _scrub_forbidden_module_attrs():
        for _mp_mod_name in ("mpmath", "mpmath.identification"):
            _mp_mod = _sys.modules.get(_mp_mod_name)
            if _mp_mod is not None and hasattr(_mp_mod, "identify"):
                try:
                    setattr(_mp_mod, "identify", _blocked_mpmath_identify)
                except Exception:
                    pass
        for _root_name, _blocked_attrs in _guarded_root_attrs.items():
            _root_mod = _sys.modules.get(_root_name)
            if _root_mod is None:
                continue
            for _attr in _blocked_attrs:
                if _attr in _root_mod.__dict__:
                    try:
                        delattr(_root_mod, _attr)
                    except Exception:
                        pass
            if _root_name not in _orig_mod_getattrs:
                _prev_getattr = _root_mod.__dict__.get("__getattr__")
                _orig_mod_getattrs[_root_name] = _prev_getattr

                def _make_guarded_getattr(_rn, _ba, _pg):
                    def _guarded_getattr(_attr_name):
                        if _attr_name in _ba:
                            _frame = _sys._getframe(1)
                            if (
                                _frame is not None
                                and _is_untrusted_frame(_frame.f_code.co_filename)
                                and not _is_scipy_clone_module_frame(_frame)
                            ):
                                raise PermissionError(
                                    f"sandbox: submodule '{_rn}.{_attr_name}' is blocked"
                                )
                            _loaded = _sys.modules.get(f"{_rn}.{_attr_name}")
                            if _loaded is not None:
                                return _loaded
                        if _pg is not None:
                            return _pg(_attr_name)
                        raise AttributeError(f"module '{_rn}' has no attribute '{_attr_name}'")

                    return _guarded_getattr

                try:
                    setattr(
                        _root_mod,
                        "__getattr__",
                        _make_guarded_getattr(_root_name, _blocked_attrs, _prev_getattr),
                    )
                except Exception:
                    pass

    def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level != 0:
            raise PermissionError("sandbox: relative imports are blocked")
        norm_name = _unicodedata.normalize("NFKC", name)
        root = norm_name.split(".")[0]
        if root not in _allowed_roots:
            raise PermissionError(f"sandbox: import of '{name}' is blocked")
        if any(norm_name == bad or norm_name.startswith(bad + ".") for bad in _forbidden_submodules):
            raise PermissionError(f"sandbox: submodule import '{name}' is blocked")
        if fromlist:
            for item in fromlist:
                norm_item = _unicodedata.normalize("NFKC", item)
                qual = f"{norm_name}.{norm_item}"
                if any(qual == bad or qual.startswith(bad + ".") for bad in _forbidden_submodules):
                    raise PermissionError(f"sandbox: submodule import '{qual}' is blocked")
        mod = _orig_import(norm_name, globals, locals, fromlist, level)
        if root == "sympy" and not _sympy_guard_state["installed"]:
            _sympy_guard_state["installed"] = True
            _sp_mod = _orig_import("sympy", None, None, (), 0)
            _sp_parser_mod = _orig_import("sympy.parsing.sympy_parser", None, None, ("eval_expr",), 0)
            _setup_sympy_eval_guard(_sp_mod, _sp_parser_mod, _restricted)
        _scrub_forbidden_module_attrs()
        return mod

    _allowed_names = (
        "print", "range", "len", "abs", "sum", "min", "max", "round", "pow", "divmod",
        "sorted", "reversed", "enumerate", "zip", "map", "filter", "any", "all",
        "isinstance", "issubclass", "int", "float", "complex", "str", "bool", "list",
        "tuple", "dict", "set", "frozenset", "slice", "repr", "iter", "next", "object",
        "AssertionError", "ValueError", "TypeError", "ZeroDivisionError", "ArithmeticError",
        "OverflowError", "FloatingPointError", "StopIteration", "NotImplementedError",
        "RuntimeError", "RecursionError", "KeyError", "IndexError", "AttributeError",
        "PermissionError", "OSError", "Exception", "BaseException", "__build_class__",
    )

    _restricted = {k: _raw_builtins[k] for k in _allowed_names if k in _raw_builtins}
    _restricted["__import__"] = _safe_import
    _require_assert = len(_sys.argv) > 3 and _sys.argv[3] == "1"

    def _is_trivial_assert_expr(_expr):
        if isinstance(_expr, _ast.Constant):
            return bool(_expr.value)
        if isinstance(_expr, _ast.UnaryOp) and isinstance(_expr.op, _ast.Not):
            if isinstance(_expr.operand, _ast.Constant):
                return not bool(_expr.operand.value)
        if (
            isinstance(_expr, _ast.Compare)
            and len(_expr.ops) == 1
            and isinstance(_expr.ops[0], (_ast.Eq, _ast.Is))
            and _ast.dump(_expr.left) == _ast.dump(_expr.comparators[0])
        ):
            return True
        return False

    class _AssertCounter(_ast.NodeTransformer):
        def visit_Assert(self, node):
            self.generic_visit(node)
            _meaningful = not _is_trivial_assert_expr(node.test)
            node.test = _ast.Call(
                func=_ast.Name(id="__vpi_check_assert__", ctx=_ast.Load()),
                args=[node.test, _ast.Constant(value=_meaningful)],
                keywords=[],
            )
            return node

    def _run_user_code(code_str, ns):
        _assert_count = [0]
        _assert_failed = [False]

        def _check_assert(val, is_meaningful):
            if not bool(val):
                _assert_failed[0] = True
                return False
            if is_meaningful:
                _assert_count[0] += 1
            return True

        _in_user_exec[0] = True
        try:
            if _require_assert:
                _tree = _ast.parse(code_str, "<verification>", "exec")
                _tree = _AssertCounter().visit(_tree)
                _ast.fix_missing_locations(_tree)
                ns["__vpi_check_assert__"] = _check_assert
                exec(compile(_tree, "<verification>", "exec"), ns)
                if _assert_failed[0]:
                    raise AssertionError("Verification script had a failed assertion.")
                if _assert_count[0] == 0:
                    raise AssertionError("Verification script executed 0 assertions at runtime.")
            else:
                exec(compile(code_str, "<verification>", "exec"), ns)
        except BaseException as _exc:
            _in_user_exec[0] = False
            _tb = _exc.__traceback__
            _traceback.print_exception(type(_exc), _exc, _tb.tb_next if _tb is not None else None)
            _sys_exit(1)
        finally:
            _in_user_exec[0] = False

    return _restricted, _run_user_code


_RESTRICTED_BUILTINS, _run_user_code = _setup_sandbox()

_ns = {
    "__name__": "__main__",
    "__builtins__": dict(_RESTRICTED_BUILTINS),
}
for _g in list(globals().keys()):
    if _g not in ("_code", "_ns", "_run_user_code"):
        globals().pop(_g, None)

_run_user_code(_code, _ns)
'''

_SANDBOX_MEMORY_BYTES = 2 * 1024**3
DEFAULT_VERIFIER_IMAGE = "vpi-verifier:latest"
# Container-private ephemeral tmpfs mount (not a host /tmp file).
_CONTAINER_TMPFS_SPEC = "/tmp:rw,noexec,nosuid,size=64m"  # nosec B108
_INTERNAL_SANDBOX_SERVER = False


def mark_sandbox_server_process(enabled: bool = True) -> None:
    """Mark the current process as the dedicated `vpi-sandbox` HTTP service."""
    global _INTERNAL_SANDBOX_SERVER
    _INTERNAL_SANDBOX_SERVER = enabled


def _is_sandbox_server_process() -> bool:
    return _INTERNAL_SANDBOX_SERVER


def _is_production() -> bool:
    return get_env("ENV", "").strip().lower() == "production"


def register_native_request_detector(prover: str, detector: Callable[[str], bool]) -> None:
    """Register a callback that determines whether a verifier invocation executes a native binary."""
    _NATIVE_REQUEST_DETECTORS[prover.strip().lower()] = detector


def is_native_verifier_request(prover: str, code: str) -> bool:
    """Return True if this verification request will execute a native binary (via registered callback)."""
    key = prover.strip().lower()
    detector = _NATIVE_REQUEST_DETECTORS.get(key)
    if detector is None:
        try:
            from .registry import get_default_registry

            get_default_registry()
        except Exception:  # noqa: BLE001
            return False
        detector = _NATIVE_REQUEST_DETECTORS.get(key)
    return bool(detector(code)) if detector is not None else False


def get_verifier_mode() -> str:
    """Return active verification isolation mode: `subprocess`, `remote`, or `container`."""
    if _is_sandbox_server_process():
        return "subprocess"
    raw = get_env("VERIFIER_MODE", "").strip().lower()
    is_prod = _is_production()
    require_container = get_env("REQUIRE_CONTAINER_SANDBOX", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    if raw == "container":
        logger.warning(
            "VPI_VERIFIER_MODE=container is deprecated and will be removed in a future release. "
            "Use VPI_VERIFIER_MODE=remote with vpi-sandbox instead."
        )
        return "container"

    if raw == "remote":
        return "remote"

    if raw in ("", "subprocess"):
        if is_prod and raw == "":
            return "remote"
        if is_prod and raw == "subprocess":
            if get_env("ALLOW_UNSAFE_SUBPROCESS_VERIFIER", "").strip() != "1":
                raise RuntimeError(
                    "VPI_VERIFIER_MODE=subprocess is disallowed in production. "
                    "Deploy vpi-sandbox and use VPI_VERIFIER_MODE=remote, or set "
                    "VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER=1 as a temporary break-glass."
                )
            return "subprocess"
        if require_container:
            raise RuntimeError(
                "VPI_REQUIRE_CONTAINER_SANDBOX=1 requires VPI_VERIFIER_MODE=remote or container"
            )
        return "subprocess"

    if is_prod:
        raise RuntimeError(
            f"Invalid VPI_VERIFIER_MODE={raw!r} in production; expected 'remote' or 'subprocess' (with break-glass)"
        )
    logger.warning("Invalid VPI_VERIFIER_MODE=%r; defaulting to 'subprocess'", raw)
    if require_container:
        raise RuntimeError(
            "VPI_REQUIRE_CONTAINER_SANDBOX=1 requires VPI_VERIFIER_MODE=remote or container"
        )
    return "subprocess"


def get_verifier_url() -> str:
    """Return the base URL of the remote verification sandbox service."""
    return get_env("VERIFIER_URL", "").strip().rstrip("/")


def get_verifier_auth_token() -> str:
    """Return configured authentication token for the sandbox service, from env or token file."""
    token = get_env("SANDBOX_AUTH_TOKEN", "").strip()
    if token:
        return token
    token_file = get_env("SANDBOX_AUTH_TOKEN_FILE", "").strip()
    if token_file:
        p = Path(token_file)
        if p.is_file():
            return p.read_text().strip()
    return ""


def validate_verifier_settings() -> None:
    """Validate sandbox configuration at application/worker startup."""
    mode = get_verifier_mode()
    is_prod = _is_production()

    if is_prod and mode == "subprocess":
        if get_env("ALLOW_UNSAFE_SUBPROCESS_VERIFIER", "").strip() == "1":
            logger.warning(
                "SECURITY WARNING: Running untrusted verification in-process in production "
                "via VPI_ALLOW_UNSAFE_SUBPROCESS_VERIFIER=1 break-glass."
            )
        else:
            raise RuntimeError(
                "VPI_VERIFIER_MODE=subprocess is disallowed in production without break-glass."
            )

    if mode == "remote":
        from urllib.parse import urlparse

        url = get_verifier_url()
        if not url:
            raise RuntimeError("VPI_VERIFIER_MODE=remote requires VPI_VERIFIER_URL to be set.")
        try:
            parsed_url = urlparse(url)
            _ = parsed_url.port
        except ValueError as exc:
            raise RuntimeError(f"VPI_VERIFIER_URL is malformed: {exc}") from exc
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname:
            raise RuntimeError(
                f"VPI_VERIFIER_URL must be a valid http:// or https:// URL with a hostname (got {url!r})"
            )
        if parsed_url.username or parsed_url.password or "@" in url:
            raise RuntimeError("VPI_VERIFIER_URL must not contain embedded credentials.")

        if is_prod:
            token = get_verifier_auth_token()
            if not token:
                raise RuntimeError(
                    "VPI_SANDBOX_AUTH_TOKEN or VPI_SANDBOX_AUTH_TOKEN_FILE is required when VPI_ENV=production."
                )
            if parsed_url.scheme == "http":
                allow_insecure = get_env("ALLOW_INSECURE_VERIFIER_URL", "").strip() == "1"
                if not allow_insecure:
                    raise RuntimeError(
                        "VPI_VERIFIER_URL must use https:// in production, or set "
                        "VPI_ALLOW_INSECURE_VERIFIER_URL=1 for internal networks."
                    )


def get_verifier_image() -> str:
    """Return configured container image for isolated verifier runs."""
    return get_env("VERIFIER_IMAGE", "").strip() or DEFAULT_VERIFIER_IMAGE


def _resolve_container_runtime() -> str | None:
    explicit = get_env("CONTAINER_RUNTIME", "").strip()
    if explicit:
        return explicit if Path(explicit).is_file() else shutil.which(explicit)
    return shutil.which("docker") or shutil.which("podman")


def _build_container_command(
    runtime: str,
    image: str,
    workdir: str,
    inner_cmd: list[str],
    *,
    memory_limit: str = "1g",
    cpus: str = "1",
    pids_limit: int = 64,
    readonly_workdir: bool = False,
    container_name: str | None = None,
    extra_mounts: list[tuple[str, str, str]] | None = None,
) -> list[str]:
    mount_mode = "ro" if readonly_workdir else "rw"
    cmd = [
        runtime,
        "run",
        "--rm",
        "-i",
    ]
    if container_name:
        cmd.extend(["--name", container_name])
    cmd.extend([
        "--network=none",
        "--read-only",
        "--tmpfs",
        _CONTAINER_TMPFS_SPEC,
        f"--pids-limit={pids_limit}",
        f"--memory={memory_limit}",
        f"--cpus={cpus}",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--user",
        "65532:65532",
        "-v",
        f"{workdir}:/work:{mount_mode}",
    ])
    if extra_mounts:
        for host, dest, mode in extra_mounts:
            cmd.extend(["-v", f"{host}:{dest}:{mode}"])
    cmd.extend([
        "-w",
        "/work",
        "-e",
        "HOME=/tmp",
        "-e",
        "OPENBLAS_MAIN_FREE=1",
        "-e",
        "OPENBLAS_NUM_THREADS=1",
        "-e",
        "OMP_NUM_THREADS=1",
        "-e",
        "MKL_NUM_THREADS=1",
        "-e",
        "NUMEXPR_NUM_THREADS=1",
        "-e",
        "VECLIB_MAXIMUM_THREADS=1",
        image,
        *inner_cmd,
    ])
    return cmd


def _run_container_contained(
    inner_cmd: list[str],
    *,
    timeout_seconds: float,
    workdir: str,
    stdin_text: str | None = None,
    memory_limit: str = "1g",
    cpus: str = "1",
    pids_limit: int = 64,
    readonly_workdir: bool = False,
    extra_mounts: list[tuple[str, str, str]] | None = None,
    max_output_bytes: int = 64 * 1024,
) -> subprocess.CompletedProcess[str]:
    runtime_fn = resolve_verifier_hook("_resolve_container_runtime", _resolve_container_runtime)
    runtime = runtime_fn()
    if not runtime:
        raise RuntimeError("VPI_VERIFIER_MODE=container requires docker or podman on PATH")
    cname = f"vpi-verify-{uuid.uuid4().hex[:12]}"
    argv = _build_container_command(
        runtime=runtime,
        image=get_verifier_image(),
        workdir=workdir,
        inner_cmd=inner_cmd,
        memory_limit=memory_limit,
        cpus=cpus,
        pids_limit=pids_limit,
        readonly_workdir=readonly_workdir,
        container_name=cname,
        extra_mounts=extra_mounts,
    )
    bounded_runner = resolve_verifier_hook("_run_bounded_subprocess", _run_bounded_subprocess)
    try:
        return bounded_runner(
            argv,
            input_text=stdin_text,
            timeout_seconds=timeout_seconds,
            max_output_bytes=max_output_bytes,
        )
    except (subprocess.TimeoutExpired, SandboxOutputLimitError):
        try:
            subprocess.run(  # nosec B603
                [runtime, "rm", "-f", cname],
                capture_output=True,
                timeout=5.0,
                check=False,
            )
        except Exception:  # noqa: BLE001  # nosec B110
            pass
        raise


def _sandbox_env(scratch: str | None = None) -> dict[str, str]:
    env = {
        "PATH": "/usr/bin:/bin",
        "OPENBLAS_MAIN_FREE": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
    }
    if scratch is not None:
        env["HOME"] = scratch
    return env


_NATIVE_LAUNCHER = r'''
import os, sys
try:
    import resource
    _cpu, _fsize, _mem = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
    for _which, _val in (
        (resource.RLIMIT_CPU, _cpu),
        (resource.RLIMIT_FSIZE, _fsize),
        (resource.RLIMIT_CORE, 0),
    ):
        try:
            resource.setrlimit(_which, (_val, _val))
        except (ValueError, OSError):
            pass
    if hasattr(resource, "RLIMIT_NPROC") and sys.platform.startswith("linux"):
        try:
            _cur_soft, _cur_hard = resource.getrlimit(resource.RLIMIT_NPROC)
            _nproc = 64 if _cur_hard == resource.RLIM_INFINITY else min(64, _cur_hard)
            resource.setrlimit(resource.RLIMIT_NPROC, (_nproc, _nproc))
        except (ValueError, OSError):
            pass
    if _mem > 0 and sys.platform.startswith("linux"):
        try:
            resource.setrlimit(resource.RLIMIT_AS, (_mem, _mem))
        except (ValueError, OSError):
            pass
except ImportError:
    pass
os.execv(sys.argv[4], sys.argv[4:])
'''

_NATIVE_FSIZE_BYTES = 16 * 1024**2
_NATIVE_VERIFIER_MEMORY_BYTES = 2 * 1024**3
_NATIVE_LEAN_MEMORY_BYTES = 8 * 1024**3  # Mathlib-backed elaboration is memory hungry (Linux only)
_NATIVE_ENV_PASSTHROUGH = ("ELAN_HOME", "LANG", "LC_ALL")


def _native_env(binary: str, *, home_dir: str | None = None) -> dict[str, str]:
    """Minimal environment for a native prover: PATH + scratch HOME + explicitly configured locale/ELAN."""
    path_dirs = [str(Path(binary).parent), "/usr/local/bin", "/usr/bin", "/bin"]
    env = {
        "PATH": os.pathsep.join(dict.fromkeys(path_dirs)),
        "OPENBLAS_MAIN_FREE": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "NUMEXPR_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
    }
    if home_dir is not None:
        env["HOME"] = home_dir
        env["TMPDIR"] = home_dir
    for key in _NATIVE_ENV_PASSTHROUGH:
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def _run_bounded_subprocess(
    argv: list[str],
    *,
    input_text: str | None = None,
    timeout_seconds: float = 5.0,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    max_output_bytes: int = 64 * 1024,
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess with bounded binary chunk reads and process group termination on timeout or limit."""
    import signal
    import threading

    is_posix = os.name == "posix"
    proc = subprocess.Popen(  # nosec B603
        argv,
        stdin=subprocess.PIPE if input_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
        cwd=cwd,
        env=env,
        start_new_session=is_posix,
    )

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    limit_exceeded = threading.Event()
    bytes_lock = threading.Lock()
    combined_bytes = [0]
    _CHUNK_SIZE = 4096

    def _kill_proc_group() -> None:
        if is_posix:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        else:
            try:
                proc.kill()
            except Exception:  # nosec B110
                pass

    def _feed_stdin() -> None:
        if proc.stdin is not None and input_text is not None:
            try:
                proc.stdin.write(input_text.encode("utf-8"))
                proc.stdin.flush()
            except (BrokenPipeError, OSError):
                pass
            finally:
                try:
                    proc.stdin.close()
                except (BrokenPipeError, OSError):
                    pass

    def _read_stream(stream, chunks: list[bytes]) -> None:
        if stream is None:
            return
        try:
            while not limit_exceeded.is_set():
                chunk = stream.read(_CHUNK_SIZE)
                if not chunk:
                    break
                with bytes_lock:
                    combined_bytes[0] += len(chunk)
                    overflow = combined_bytes[0] > max_output_bytes
                if overflow:
                    limit_exceeded.set()
                    _kill_proc_group()
                    break
                chunks.append(chunk)
        except Exception:  # nosec B110
            pass
        finally:
            try:
                stream.close()
            except Exception:  # nosec B110
                pass

    stdin_thread = threading.Thread(target=_feed_stdin, daemon=True)
    stdout_thread = threading.Thread(target=_read_stream, args=(proc.stdout, stdout_chunks), daemon=True)
    stderr_thread = threading.Thread(target=_read_stream, args=(proc.stderr, stderr_chunks), daemon=True)

    stdin_thread.start()
    stdout_thread.start()
    stderr_thread.start()

    try:
        proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _kill_proc_group()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            pass
        stdout_thread.join(timeout=1.0)
        stderr_thread.join(timeout=1.0)
        raise subprocess.TimeoutExpired(argv, timeout_seconds) from None

    stdout_thread.join(timeout=1.0)
    stderr_thread.join(timeout=1.0)

    if limit_exceeded.is_set():
        raise SandboxOutputLimitError(f"Output exceeded {max_output_bytes} bytes limit.")

    return subprocess.CompletedProcess(
        args=argv,
        returncode=proc.returncode,
        stdout=b"".join(stdout_chunks).decode("utf-8", errors="replace"),
        stderr=b"".join(stderr_chunks).decode("utf-8", errors="replace"),
    )


_EXTRA_SECRET_MOUNT_DIRS: set[str] = set()


def _is_shared_temp_dir(path: str) -> bool:
    """Return True when `path` is `/` or the system temp root (`/tmp`, `tempfile.gettempdir()`)."""
    raw = str(path).strip()
    if not raw or raw == "/":
        return True
    real = os.path.realpath(raw)
    temp_roots = {os.path.realpath(tempfile.gettempdir())}
    if os.name == "posix":
        temp_roots.add(os.path.realpath("/tmp"))  # nosec B108 - comparing against system /tmp root
    return real in temp_roots or real == "/"


def register_secret_mount_dir(path: str | Path) -> None:
    """Register a secret mount directory to mask with tmpfs when bubblewrap is usable."""
    raw = str(path).strip()
    if raw and not _is_shared_temp_dir(raw):
        _EXTRA_SECRET_MOUNT_DIRS.add(raw)


@functools.lru_cache(maxsize=4)
def _bwrap_is_usable(bwrap_bin: str) -> bool:
    """Probe whether bubblewrap user namespaces and mount flags are permitted under current policy."""
    try:
        # Static probe command matching the mount flags used by _run_native_contained (no user input).
        res = subprocess.run(  # nosec B603
            [
                bwrap_bin,
                "--ro-bind",
                "/",
                "/",
                "--dev",
                "/dev",
                "--proc",
                "/proc",
                "--unshare-pid",
                "--unshare-net",
                # Mounts a private in-memory tmpfs over /tmp inside the bwrap probe namespace (bandit B108).
                "--tmpfs",
                "/tmp",  # nosec B108
                "--die-with-parent",
                "--",
                "/bin/true",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3.0,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _secret_mount_dirs() -> list[str]:
    """Return existing container/K8s secret directories to mask when bubblewrap is usable."""
    candidates: list[str] = [
        "/run/secrets",
        "/var/run/vpi/sandbox",
        "/var/run/vpi/sandbox-tls",
        *sorted(_EXTRA_SECRET_MOUNT_DIRS),
    ]
    for env_key in (*env_names("SANDBOX_AUTH_TOKEN_FILE"), *env_names("SANDBOX_TLS_KEY_FILE")):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            parent = str(Path(raw).parent)
            if parent and parent != "/":
                candidates.append(parent)
    existing: list[str] = []
    for path in dict.fromkeys(candidates):
        if os.path.isdir(path) and not _is_shared_temp_dir(path):
            existing.append(os.path.realpath(path))
    return list(dict.fromkeys(existing))


def _run_native_contained(
    cmd: list[str],
    *,
    timeout_seconds: float,
    cwd: str,
    memory_bytes: int = _NATIVE_VERIFIER_MEMORY_BYTES,
    home_dir: str | None = None,
    readonly_workdir: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run a native prover binary (absolute path in `cmd[0]`) with scratch cwd/HOME, scrubbed env, and rlimits."""
    if get_verifier_mode() == "remote":
        raise RemoteModeLocalExecutionError(
            "Local native execution is disallowed when VPI_VERIFIER_MODE=remote."
        )

    if get_verifier_mode() == "container":
        cwd_real = os.path.realpath(cwd)
        inner_cmd = [Path(cmd[0]).name]
        extra_mounts: list[tuple[str, str, str]] = []
        for idx, arg in enumerate(cmd[1:]):
            try:
                arg_real = os.path.realpath(arg)
                if arg_real.startswith(cwd_real + os.sep):
                    inner_cmd.append("/work/" + os.path.relpath(arg_real, cwd_real))
                elif os.path.isfile(arg_real):
                    parent_real = os.path.dirname(arg_real)
                    basename = os.path.basename(arg_real)
                    dest_dir = f"/work-input-{idx}"
                    extra_mounts.append((parent_real, dest_dir, "ro"))
                    inner_cmd.append(f"{dest_dir}/{basename}")
                elif os.path.isdir(arg_real):
                    dest_dir = f"/work-ro-{idx}"
                    extra_mounts.append((arg_real, dest_dir, "ro"))
                    inner_cmd.append(dest_dir)
                else:
                    inner_cmd.append(arg)
            except Exception:  # noqa: BLE001
                inner_cmd.append(arg)
        mem_gb = max(1, memory_bytes // (1024**3))
        container_runner = resolve_verifier_hook(
            "_run_container_contained", _run_container_contained
        )
        run_kwargs: dict[str, object] = {
            "timeout_seconds": timeout_seconds,
            "workdir": cwd,
            "memory_limit": f"{mem_gb}g",
        }
        if readonly_workdir:
            run_kwargs["readonly_workdir"] = True
        if extra_mounts:
            run_kwargs["extra_mounts"] = extra_mounts
        return container_runner(inner_cmd, **run_kwargs)  # type: ignore[arg-type]

    argv = [
        get_sympy_python(),
        "-I",
        "-B",
        "-c",
        _NATIVE_LAUNCHER,
        str(int(timeout_seconds) + 2),
        str(_NATIVE_FSIZE_BYTES),
        str(memory_bytes),
        *cmd,
    ]
    effective_home = home_dir or cwd
    secret_dirs = _secret_mount_dirs() if os.name == "posix" else []
    if os.name == "posix":
        bwrap_bin = shutil.which("bwrap")
        if bwrap_bin and _bwrap_is_usable(bwrap_bin):
            cwd_real = os.path.realpath(cwd)
            home_real = os.path.realpath(effective_home)
            if cwd_real == "/" or any(
                cwd_real == sd or cwd_real.startswith(sd + "/") for sd in secret_dirs
            ):
                raise RuntimeError(
                    "Refusing to bind-mount unsafe working directory in native sandbox."
                )
            cwd_bind_flag = "--ro-bind" if readonly_workdir else "--bind"
            bwrap_argv = [
                bwrap_bin,
                "--ro-bind",
                "/",
                "/",
                "--dev",
                "/dev",
                "--proc",
                "/proc",
                "--unshare-pid",
                "--unshare-net",
                # Mounts a private in-memory tmpfs over /tmp inside the bwrap namespace (bandit B108).
                "--tmpfs",
                "/tmp",  # nosec B108
            ]
            for sd in secret_dirs:
                bwrap_argv.extend(["--tmpfs", sd])
            bwrap_argv.extend([cwd_bind_flag, cwd_real, cwd_real])
            if (
                home_real != cwd_real
                and home_real != "/"
                and not any(
                    home_real == sd or home_real.startswith(sd + "/") for sd in secret_dirs
                )
            ):
                bwrap_argv.extend(["--bind", home_real, home_real])
            # Re-expose any host cmd paths under /tmp (e.g. PhysLean scratch scripts or test binaries)
            # read-only inside the private --tmpfs /tmp namespace.
            tmp_roots = (
                os.path.realpath("/tmp"),  # nosec B108
                os.path.realpath(tempfile.gettempdir()),
            )
            ro_bound: set[str] = set()
            for arg in cmd:
                if not arg or arg.startswith("-"):
                    continue
                if not os.path.exists(arg):
                    continue
                arg_real = os.path.realpath(arg)
                if arg_real in ro_bound:
                    continue
                if not any(arg_real.startswith(root + os.sep) for root in tmp_roots):
                    continue
                if (
                    arg_real == cwd_real
                    or arg_real.startswith(cwd_real + os.sep)
                    or arg_real == home_real
                    or arg_real.startswith(home_real + os.sep)
                    or any(arg_real == sd or arg_real.startswith(sd + os.sep) for sd in secret_dirs)
                ):
                    continue
                ro_bound.add(arg_real)
                bwrap_argv.extend(["--ro-bind", arg_real, arg_real])
            bwrap_argv.extend(["--chdir", cwd_real, "--die-with-parent", "--", *argv])
            argv = bwrap_argv
    bounded_runner = resolve_verifier_hook("_run_bounded_subprocess", _run_bounded_subprocess)
    return bounded_runner(
        argv,
        timeout_seconds=timeout_seconds,
        cwd=cwd,
        env=_native_env(cmd[0], home_dir=effective_home),
    )


def _execute_python_sandbox(
    code: str,
    prover: str,
    engine_used: str,
    display_code: str,
    timeout_seconds: float = 5.0,
    require_assertion: bool = False,
    *,
    profile: SandboxProfile | None = None,
) -> ProverCheckResult:
    if get_verifier_mode() == "remote":
        raise RemoteModeLocalExecutionError(
            "Local Python sandbox execution is disallowed when VPI_VERIFIER_MODE=remote."
        )

    started = time.perf_counter()
    validator = resolve_verifier_hook("validate_verification_ast", validate_verification_ast)
    try:
        if profile is not None:
            validator(code, require_assertion=require_assertion, profile=profile)
        else:
            validator(code, require_assertion=require_assertion)
    except UnsafeVerificationCodeError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover=prover,
            engine_used=engine_used,
            code=display_code,
            status="FAILED",
            stdout="",
            stderr=f"AST Sandbox Rejection: {exc}",
            duration_ms=round(elapsed_ms, 2),
        )

    python_exe = (
        get_sandbox_python(profile.probe_modules)
        if profile is not None
        else get_sympy_python()
    )

    profile_arg = (
        json.dumps(
            {
                "allowed": sorted(profile.allowed_modules),
                "forbidden": sorted(FORBIDDEN_SUBMODULES | profile.forbidden_submodules),
                "extra_always_blocked": sorted(profile.forbidden_submodules - FORBIDDEN_SUBMODULES),
            }
        )
        if profile is not None
        else ""
    )

    try:
        mode = get_verifier_mode()
        with tempfile.TemporaryDirectory(prefix="vpi-sandbox-") as scratch:
            if mode == "container":
                container_runner = resolve_verifier_hook(
                    "_run_container_contained", _run_container_contained
                )
                container_argv = [
                    "python3",
                    "-I",
                    "-B",
                    "-c",
                    _SANDBOX_RUNNER,
                    str(int(timeout_seconds) + 2),
                    str(_SANDBOX_MEMORY_BYTES),
                    "1" if require_assertion else "0",
                ]
                if profile_arg:
                    container_argv.append(profile_arg)
                proc = container_runner(
                    container_argv,
                    timeout_seconds=timeout_seconds,
                    workdir=scratch,
                    stdin_text=code,
                    readonly_workdir=True,
                )
            else:
                bounded_runner = resolve_verifier_hook("_run_bounded_subprocess", _run_bounded_subprocess)
                sub_argv = [
                    python_exe,
                    "-I",
                    "-B",
                    "-c",
                    _SANDBOX_RUNNER,
                    str(int(timeout_seconds) + 2),
                    str(_SANDBOX_MEMORY_BYTES),
                    "1" if require_assertion else "0",
                ]
                if profile_arg:
                    sub_argv.append(profile_arg)
                proc = bounded_runner(
                    sub_argv,
                    input_text=code,
                    timeout_seconds=timeout_seconds,
                    cwd=scratch,
                    env=_sandbox_env(scratch),
                )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        stdout = (proc.stdout or "").strip()
        stderr = (proc.stderr or "").strip()

        if proc.returncode != 0:
            status: VerificationStatus = "FAILED"
        elif "WARNING:" in stdout:
            status = "WARNING"
        else:
            status = "VERIFIED"

        return ProverCheckResult(
            prover=prover,
            engine_used=engine_used,
            code=display_code,
            status=status,
            stdout=stdout[:3000],
            stderr=stderr[:3000],
            duration_ms=round(elapsed_ms, 2),
        )
    except subprocess.TimeoutExpired:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover=prover,
            engine_used=engine_used,
            code=display_code,
            status="FAILED",
            stdout="",
            stderr=f"Execution timed out after {timeout_seconds:.1f}s.",
            duration_ms=round(elapsed_ms, 2),
        )
    except SandboxOutputLimitError:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover=prover,
            engine_used=engine_used,
            code=display_code,
            status="FAILED",
            stdout="",
            stderr="Output exceeded 64 KiB limit.",
            duration_ms=round(elapsed_ms, 2),
        )
    except RuntimeError as exc:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        return ProverCheckResult(
            prover=prover,
            engine_used=engine_used,
            code=display_code,
            status="FAILED",
            stdout="",
            stderr=f"Container Sandbox Error: {exc}",
            duration_ms=round(elapsed_ms, 2),
        )
