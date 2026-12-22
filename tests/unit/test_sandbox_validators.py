"""Unit tests: static validators reject unsafe SymPy / Cadabra / Lean code before any subprocess starts."""

from __future__ import annotations

import pytest

from backend.verifier import run_cadabra_verification, run_lean4_verification, run_sympy_check


@pytest.mark.parametrize(
    "code",
    [
        "import sympy as sp\nassert sp.sympify('1')",
        "from sympy import sympify\nassert sympify('1')",
        "from sympy import lambdify\nassert lambdify",
        "import numpy as np\nassert np.load",
        "import numpy as np\nassert np.ctypeslib",
        "import sympy as sp\nassert sp.os",
    ],
)
@pytest.mark.unit
def test_string_eval_and_file_apis_rejected_statically(code: str) -> None:
    res = run_sympy_check(code)
    assert res.status == "FAILED"
    assert "AST Sandbox Rejection" in res.stderr


@pytest.mark.parametrize("code", ["print('trivial')", "assert True\nprint(1)", "assert 1"])
@pytest.mark.unit
def test_script_without_real_assertion_is_not_verified(code: str) -> None:
    res = run_sympy_check(code)
    assert res.status == "FAILED"
    assert "assert" in res.stderr


@pytest.mark.parametrize(
    "snippet",
    [
        'open("/etc/passwd")\nassert_zero(x)',
        'open ( "x" )\ncanonicalise(x)',
        "import os\nassert_zero(x)",
        "from os import system\nassert_zero(x)",
        "x = getattr(y, 'z')\nassert_zero(x)",
        "assert_zero(x) # __import__",
    ],
)
@pytest.mark.unit
def test_cadabra_validator_rejects_python_escapes(snippet: str) -> None:
    res = run_cadabra_verification(snippet)
    assert res.status == "FAILED"
    assert "Forbidden" in res.stderr


@pytest.mark.parametrize(
    "lean",
    [
        "open IO in\ntheorem t (x : ℝ) : x = x := by\n  rfl",
        "import Lean\ntheorem t (x : ℝ) : x = x := by\n  rfl",
        'run_cmd IO.println "x"\ntheorem t (x : ℝ) : x = x := by\n  rfl',
        "#eval IO.FS.readFile \"/etc/passwd\"\ntheorem t (x : ℝ) : x = x := by\n  rfl",
        "theorem t (x : ℝ) : x = x := by\n  native_decide",
        "elab \"evil\" : command => pure ()\ntheorem t (x : ℝ) : x = x := by\n  rfl",
    ],
)
@pytest.mark.unit
def test_lean_validator_rejects_metaprogramming_and_io(lean: str) -> None:
    res = run_lean4_verification(lean)
    assert res.status == "FAILED"
    assert res.engine_used == "lean4-soundness-gate"


@pytest.mark.parametrize(
    "code",
    [
        "import sympy\nexit()\nassert sympy.Integer(1) == 2",
        "import sympy\nquit()\nassert sympy.Integer(1) == 2",
        "import sympy\nraise SystemExit\nassert sympy.Integer(1) == 2",
        "import sympy\ntry:\n    assert sympy.Integer(1) == 2\nexcept AssertionError:\n    pass",
        "import sympy\ntry:\n    assert sympy.Integer(1) == 2\nexcept Exception:\n    pass",
        "import sympy\ntry:\n    assert sympy.Integer(1) == 2\nexcept (ValueError, AssertionError):\n    pass",
        "import sympy\ntry:\n    assert sympy.Integer(1) == 2\nexcept:\n    pass",
    ],
)
@pytest.mark.unit
def test_early_exit_and_swallowed_assertions_are_rejected(code: str) -> None:
    res = run_sympy_check(code)
    assert res.status == "FAILED"
    assert "AST Sandbox Rejection" in res.stderr


@pytest.mark.parametrize(
    "code",
    [
        "import sympy\nx = sympy.Symbol('x')\nassert x == x",
        "assert 1 + 1 == 1 + 1",
        "x = 3\nassert x <= x",
        "import sympy as sp\nx = sp.Symbol('x')\nassert x - x == 0",
        "import sympy as sp\nx = sp.Symbol('x')\nassert sp.simplify(x - x) == 0",
        "import sympy as sp\nx = sp.Symbol('x')\nassert sp.expand(x - x) == 0",
        "import sympy as sp\nx = sp.Symbol('x')\nassert x / x == 1",
        "import sympy as sp\nx = sp.Symbol('x')\nassert sp.simplify(x / x) == 1",
        "import sympy as sp\nx = sp.Symbol('x')\nassert sp.Eq(x, x)",
        "assert not False",
        "assert not 0",
        "x = 3\nassert x == 0 or True",
        "x = 3\nassert True and (x == x)",
        "if False:\n    assert 1 == 2",
        "while False:\n    assert 1 == 2",
        "def unused():\n    assert 1 == 2",
    ],
)
@pytest.mark.unit
def test_tautological_and_unreachable_assertions_do_not_count(code: str) -> None:
    res = run_sympy_check(code)
    assert res.status == "FAILED"
    assert "assert" in res.stderr


@pytest.mark.unit
def test_all_preset_scenario_sympy_scripts_pass_hardened_ast_gate() -> None:
    from backend.provers.sandbox import validate_verification_ast
    from backend.scenarios import PRESET_SCENARIOS, get_benchmark_blueprint

    for sc in PRESET_SCENARIOS:
        bp = get_benchmark_blueprint(sc["key"], sc["problem"])
        for prop in bp["proposals_gen1"]:
            code = prop.get("sympy_code", "")
            if code.strip():
                validate_verification_ast(code, require_assertion=True)
            patch = prop.get("repair_patch") or {}
            if patch.get("patched_sympy_code", "").strip():
                validate_verification_ast(patch["patched_sympy_code"], require_assertion=True)
        g2 = bp.get("gen2_refined_proposal") or {}
        if g2.get("sympy_code", "").strip():
            validate_verification_ast(g2["sympy_code"], require_assertion=True)


@pytest.mark.unit
def test_non_swallowing_handlers_remain_allowed() -> None:
    from backend.provers.sandbox import validate_verification_ast

    validate_verification_ast(
        "import sympy\ntry:\n    y = int('x')\nexcept ValueError:\n    y = 0\nassert sympy.Integer(y) == 0",
        require_assertion=True,
    )
