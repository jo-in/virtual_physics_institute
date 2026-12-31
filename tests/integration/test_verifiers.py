"""Integration tests: SymPy / Cadabra2 / Lean 4 verifiers running through the real sandbox subprocess."""

from __future__ import annotations

import pytest

from backend.verifier import (
    detect_prover_toolchains,
    run_cadabra_verification,
    run_lean4_verification,
    run_sympy_verification,
    run_verification_suite,
)


@pytest.mark.integration
def test_sympy_ast_sandbox_safety_and_math() -> None:
    # 1. Valid symbolic check passes
    ok = run_sympy_verification(
        "import sympy as sp\nx = sp.Symbol('x')\nassert sp.simplify((x+1)**2 - (x**2 + 2*x + 1)) == 0\nprint('OK')"
    )
    assert ok.status == "VERIFIED"
    assert "OK" in ok.stdout

    # 2. Algebraically broken assertion fails cleanly
    bad_math = run_sympy_verification("import sympy as sp\nassert 1 == 2, 'broken identity'")
    assert bad_math.status == "FAILED"
    assert "AssertionError" in bad_math.stderr

    # 3. Unsafe OS import is blocked at AST validation before execution
    blocked_import = run_sympy_verification("import os\nprint(os.getcwd())")
    assert blocked_import.status == "FAILED"
    assert "AST Sandbox Rejection" in blocked_import.stderr

    # 4. Unsafe dunder attribute escape is blocked
    blocked_dunder = run_sympy_verification("x = ().__class__.__bases__")
    assert blocked_dunder.status == "FAILED"
    assert "AST Sandbox Rejection" in blocked_dunder.stderr


@pytest.mark.integration
def test_cadabra2_tensor_bianchi_and_fierz_verifier() -> None:
    toolchains = detect_prover_toolchains()
    assert set(toolchains.keys()) == {"sympy", "cadabra2", "lean4"}

    # 1. Valid GR Riemann Bianchi + Symmetric/Antisymmetric contraction + YM Jacobi + 4D Fierz
    valid_cdb = r"""
    {a, b, c, d, \mu, \nu}::Indices(spacetime).
    R_{a b c d}::RiemannTensor.
    F_{\mu \nu}::AntiSymmetric.
    S^{\mu \nu}::Symmetric.
    bianchi := R_{a b c d} + R_{a c d b} + R_{a d b c};
    young_project_tensor(bianchi);
    assert_zero(bianchi);
    contr := S^{\mu \nu} F_{\mu \nu};
    canonicalise(contr);
    assert_zero(contr);
    bianchi_ym_cyclic_check();
    fierz_chiral_check(-1);
    fierz_lr_check(2);
    """
    res_ok = run_cadabra_verification(valid_cdb)
    assert res_ok.status == "VERIFIED"
    assert "VERIFIED" in res_ok.stdout

    # 2. Broken Bianchi sign fails tensor projection
    bad_bianchi = r"""
    {a, b, c, d}::Indices(spacetime).
    R_{a b c d}::RiemannTensor.
    bad := R_{a b c d} + R_{a c d b} - R_{a d b c};
    young_project_tensor(bad);
    assert_zero(bad);
    """
    assert run_cadabra_verification(bad_bianchi).status == "FAILED"

    # 3. Wrong 4D Chiral Fierz sign (+1 instead of -1) fails 256-component check
    bad_fierz = "fierz_chiral_check(1);"
    assert run_cadabra_verification(bad_fierz).status == "FAILED"

    # 4. Unsafe system escape in Cadabra2 script is rejected
    unsafe_cdb = "import os\nassert_zero(x);"
    res_unsafe = run_cadabra_verification(unsafe_cdb)
    assert res_unsafe.status == "FAILED"
    assert "Forbidden" in res_unsafe.stderr


@pytest.mark.integration
def test_lean4_physlean_soundness_and_calc_proofs() -> None:
    # 1. Valid PhysLean theorem with multi-step calc proof passes (even with -- sorry in comment)
    valid_lean = r"""
    import PhysLean.QCD.ConfiningStrings
    -- Note: no sorry allowed in proof body!
    theorem casimir_center_reflection (N k : ℝ) (hN : N > 1) :
        (N - k) * (N - (N - k)) / (N - 1) = k * (N - k) / (N - 1) := by
      calc
        (N - k) * (N - (N - k)) / (N - 1) = (N - k) * k / (N - 1) := by ring
        _ = k * (N - k) / (N - 1) := by ring
    """
    res_ok = run_lean4_verification(valid_lean)
    if res_ok.engine_used == "lean4-equational-kernel":
        assert res_ok.status == "WARNING"
        assert "casimir_center_reflection: symbolic identity check passed" in res_ok.stdout
    else:
        assert res_ok.status == "VERIFIED"

    # 1b. Physlib (renamed successor of PhysLean) imports are also permitted
    physlib_lean = r"""
    import Physlib.ClassicalMechanics.Basic
    theorem energy_sum_comm (T V : ℝ) : T + V = V + T := by ring
    """
    res_physlib = run_lean4_verification(physlib_lean)
    assert res_physlib.status in {"VERIFIED", "WARNING"}, res_physlib.stderr

    # 2. Proof cheating with `sorry` or `axiom` is blocked by Soundness Gate
    res_sorry = run_lean4_verification("theorem bogus (x : ℝ) : x = x + 1 := by sorry")
    assert res_sorry.status == "FAILED"
    assert "Soundness Rejection" in res_sorry.stderr

    # 3. Broken intermediate `calc` step fails verification even if overall goal were true
    bad_calc = r"""
    theorem broken_intermediate_step (x : ℝ) : (x + 1) ^ 2 = x ^ 2 + 2 * x + 1 := by
      calc
        (x + 1) ^ 2 = x ^ 2 + 3 * x + 1 := by ring
        _ = x ^ 2 + 2 * x + 1 := by ring
    """
    assert run_lean4_verification(bad_calc).status == "FAILED"

    # 4. Multi-prover suite conjunction: fails overall if SymPy passes but Lean 4 fails
    suite = run_verification_suite(
        sympy_code="import sympy as sp\nassert 2 + 2 == 4",
        cadabra_code="fierz_chiral_check(-1);",
        lean4_code="theorem false_claim (x : ℝ) : x + 1 = x + 2 := by ring",
    )
    assert suite.status == "FAILED"
    assert len(suite.checks) == 3
    assert [c.status for c in suite.checks] == ["VERIFIED", "VERIFIED", "FAILED"]
