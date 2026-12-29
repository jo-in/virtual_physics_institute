"""Unit tests for vpi_physics hardcoded-intermediate AST detector and schema sync."""

from __future__ import annotations

import pytest
from vpi_physics.payloads import REFEREE_SIGNOFF_JSON_SCHEMA
from vpi_physics.verifiers.coupling import (
    analyze_verification_strength,
    detect_hardcoded_intermediates,
)


@pytest.mark.unit
def test_detect_hardcoded_intermediates_flags_tautology_including_annassign_and_tuple() -> None:
    hardcoded_script = (
        "import sympy as sp\n"
        "g, h = sp.symbols('g h', real=True)\n"
        "vev_x4: sp.Expr = sp.Rational(3, 4)\n"
        "vev_x6 = sp.Rational(15, 8)\n"
        "m2_x4, m4_x4 = 3 * sp.sqrt(2) / 2, sp.sqrt(6) / 2\n"
        "RESULT_EXPR = sp.expand(sp.Rational(1, 2) + g * vev_x4 + h * vev_x6)\n"
        "assert RESULT_EXPR.coeff(g) == sp.Rational(3, 4)\n"
    )
    is_hc, count = detect_hardcoded_intermediates(hardcoded_script)
    assert is_hc is True
    assert count == 4
    strength = analyze_verification_strength(hardcoded_script, r"E_0 = \frac{1}{2} + \frac{3}{4}g")
    assert any("hardcoded numeric/rational intermediates" in w for w in strength.warnings)


@pytest.mark.unit
def test_detect_hardcoded_intermediates_allows_first_principles_and_algebraic_derivations() -> None:
    first_principles_script = (
        "import sympy as sp\n"
        "g, h = sp.symbols('g h', real=True)\n"
        "N = 8\n"
        "a = sp.zeros(N, N)\n"
        "for n in range(1, N):\n"
        "    a[n - 1, n] = sp.sqrt(n)\n"
        "x = (a + a.T) / sp.sqrt(2)\n"
        "x4 = x**4\n"
        "RESULT_EXPR = sp.Rational(1, 2) + g * x4[0, 0]\n"
        "assert RESULT_EXPR.subs({g: 0, h: 0}) == sp.Rational(1, 2)\n"
    )
    is_hc_fp, _ = detect_hardcoded_intermediates(first_principles_script)
    assert is_hc_fp is False

    algebraic_script = (
        "import sympy as sp\n"
        "x = sp.Symbol('x')\n"
        "c1, c2, c3, c4 = sp.Rational(1, 2), sp.Rational(3, 4), sp.Rational(5, 6), sp.Rational(7, 8)\n"
        "expr = sp.factor((c1 * x + c2) * (c3 * x + c4))\n"
        "assert sp.simplify(expr - (c1 * x + c2) * (c3 * x + c4)) == 0\n"
    )
    is_hc_alg, _ = detect_hardcoded_intermediates(algebraic_script)
    assert is_hc_alg is False


@pytest.mark.unit
def test_vpi_physics_referee_signoff_schema_includes_mismatches() -> None:
    assert "mismatches" in REFEREE_SIGNOFF_JSON_SCHEMA["properties"]
    assert "mismatches" in REFEREE_SIGNOFF_JSON_SCHEMA["required"]
