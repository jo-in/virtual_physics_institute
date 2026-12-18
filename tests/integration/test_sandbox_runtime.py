"""Integration tests: sandbox behaviour that needs a real subprocess (audit hook, timeouts, legitimate scripts)."""

from __future__ import annotations

import subprocess
import tempfile

import pytest

from backend import verifier
from backend.verifier import run_lean4_verification, run_sympy_check

GOOD = (
    "import sympy as sp\n"
    "x = sp.Symbol('x')\n"
    "assert sp.simplify((x + 1)**2 - (x**2 + 2*x + 1)) == 0\n"
    "print('ok')"
)


@pytest.mark.integration
def test_legitimate_script_still_verifies() -> None:
    res = run_sympy_check(GOOD)
    assert res.status == "VERIFIED"
    assert "ok" in res.stdout


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os').getcwd()",
        "().__class__.__mro__",
        "getattr(S, '__class__')",
        "f'{__import__(\"os\")}'",
        "open('/etc/passwd')",
    ],
)
@pytest.mark.integration
def test_implicit_sympy_string_eval_is_neutralised(expr: str) -> None:
    # `sp.S` / `sp.simplify` sympify string arguments -> eval; the runtime guard must refuse them.
    for call in ("sp.S", "sp.simplify"):
        res = run_sympy_check(f"import sympy as sp\nassert {call}({expr!r})")
        assert res.status == "FAILED", f"{call}({expr!r}) escaped: {res.stdout}"
        assert "/Users" not in res.stdout and "/home" not in res.stdout


@pytest.mark.integration
def test_benign_string_sympification_still_works() -> None:
    assert run_sympy_check("import sympy as sp\nassert sp.S('2+2') == 4").status == "VERIFIED"
    assert run_sympy_check("import sympy as sp\nx = sp.Symbol('x')\nassert sp.S('sin(x) + cos(x)')").status == "VERIFIED"


@pytest.mark.integration
def test_runtime_audit_hook_blocks_even_if_ast_filter_is_bypassed() -> None:
    """Defence in depth: feed hostile code straight to the runner, skipping the AST pre-filter."""
    hostile = (
        "results = []\n"
        "for attempt in (\n"
        "    lambda: __import__('os').system('echo pwned'),\n"
        "    lambda: __import__('socket').create_connection(('127.0.0.1', 9)),\n"
        "    lambda: __import__('subprocess').run(['echo', 'pwned']),\n"
        "):\n"
        "    try:\n"
        "        attempt()\n"
        "        results.append('ALLOWED')\n"
        "    except PermissionError:\n"
        "        results.append('blocked')\n"
        "print(','.join(results))\n"
    )
    with tempfile.TemporaryDirectory() as scratch:
        proc = subprocess.run(
            [
                verifier.get_sympy_python(),
                "-I",
                "-B",
                "-c",
                verifier._SANDBOX_RUNNER,
                "5",
                str(verifier._SANDBOX_MEMORY_BYTES),
            ],
            input=hostile,
            capture_output=True,
            text=True,
            timeout=20,
            cwd=scratch,
            env=verifier._sandbox_env(),
            check=False,
        )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == ",".join(["blocked"] * 3)
    assert "pwned" not in proc.stdout


@pytest.mark.integration
def test_cpu_bound_script_times_out() -> None:
    res = run_sympy_check("x = 0\nwhile True:\n    x += 1\nassert x", timeout_seconds=1.0)
    assert res.status == "FAILED"
    assert "timed out" in res.stderr


@pytest.mark.integration
def test_lean_kernel_no_longer_assumes_every_variable_positive() -> None:
    # sqrt(x^2) = x is FALSE over the reals; it only holds under a positivity hypothesis.
    false_over_reals = run_lean4_verification(
        "theorem t (x : ℝ) : Real.sqrt (x^2) = x := by\n  simp"
    )
    assert false_over_reals.status == "FAILED"

    with_hypothesis = run_lean4_verification(
        "theorem t (x : ℝ) (hx : x > 0) : Real.sqrt (x^2) = x := by\n  simp"
    )
    if with_hypothesis.engine_used == "lean4-equational-kernel":
        assert with_hypothesis.status == "VERIFIED"
        assert "NOT a Lean proof" in with_hypothesis.stdout


@pytest.mark.integration
@pytest.mark.parametrize("exit_stmt", ["exit()", "quit()", "raise SystemExit", "raise SystemExit(0)"])
def test_runner_never_reports_success_for_early_exit(exit_stmt: str) -> None:
    """Defense in depth: even if the static filter were bypassed, the runner must exit non-zero."""
    script = f"{exit_stmt}\nassert 1 == 2\n"
    with tempfile.TemporaryDirectory() as scratch:
        proc = subprocess.run(
            [
                verifier.get_sympy_python(),
                "-I",
                "-B",
                "-c",
                verifier._SANDBOX_RUNNER,
                "5",
                str(verifier._SANDBOX_MEMORY_BYTES),
            ],
            input=script,
            capture_output=True,
            text=True,
            timeout=20,
            cwd=scratch,
            env=verifier._sandbox_env(),
            check=False,
        )
    assert proc.returncode != 0
