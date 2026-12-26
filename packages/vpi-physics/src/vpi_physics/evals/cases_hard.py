"""Three-tier hard theoretical & numerical physics benchmark ladder with independent oracles."""

from __future__ import annotations

from agentic_science_core.evals.schemas import EvalCase, EvalCriterion

from .cases import _oracle_preamble

_KERR_ISCO_ORACLE = (
    _oracle_preamble({"a_star": "real=True, nonnegative=True"})
    + "_Z1_exp = 1 + (1 - _a_star**2)**_osp.Rational(1, 3) * (\n"
    + "    (1 + _a_star)**_osp.Rational(1, 3) + (1 - _a_star)**_osp.Rational(1, 3)\n"
    + ")\n"
    + "_Z2_exp = _osp.sqrt(3 * _a_star**2 + _Z1_exp**2)\n"
    + "_expected = 3 + _Z2_exp - _osp.sqrt((3 - _Z1_exp) * (3 + _Z1_exp + 2 * _Z2_exp))\n"
    + "assert abs(float(_cand_expr.subs(_a_star, 0).evalf()) - 6.0) < 1e-6\n"
    + "assert abs(float(_cand_expr.subs(_a_star, _osp.Float('0.5')).evalf()) - 4.23300253) < 1e-6\n"
    + "assert abs(float(_cand_expr.subs(_a_star, _osp.Float('0.9')).evalf()) - 2.32088304) < 1e-6\n"
    + "for _pt in (_osp.Float('0.25'), _osp.Float('0.75')):\n"
    + "    _c_val = float(_cand_expr.subs(_a_star, _pt).evalf())\n"
    + "    _e_val = float(_expected.subs(_a_star, _pt).evalf())\n"
    + "    assert abs(_c_val - _e_val) < 1e-6, f'Kerr ISCO mismatch at {_pt}: {_c_val} vs {_e_val}'\n"
    + "_lim_ext = _osp.limit(_cand_expr, _a_star, 1, dir='-')\n"
    + "assert abs(float(_lim_ext.evalf()) - 1.0) < 1e-6, f'Extremal Kerr limit mismatch: {_lim_ext}'\n"
    + 'print("ORACLE_PASS")\n'
)

_ISING_ONSAGER_ORACLE = (
    _oracle_preamble({"J": "positive=True"})
    + "_expected = 2 * _J / _osp.log(1 + _osp.sqrt(2))\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Onsager T_c mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_osp.sinh(2 * _J / _cand_expr).rewrite(_osp.exp) - 1) == 0\n"
    + "assert abs(float(_cand_expr.subs(_J, 1).evalf()) - 2.2691853142) < 1e-6\n"
    + 'print("ORACLE_PASS")\n'
)

_COLEMAN_WEINBERG_ORACLE = (
    _oracle_preamble({"phi": "positive=True", "lam": "positive=True", "mu": "positive=True"})
    + "_expected = (\n"
    + "    _lam * _phi**4 / 24\n"
    + "    + (_lam**2 * _phi**4 / (256 * _osp.pi**2)) * (_osp.log(_phi**2 / _mu**2) - _osp.Rational(25, 6))\n"
    + ")\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Coleman-Weinberg V_eff mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_osp.diff(_cand_expr, _phi, 4).subs(_phi, _mu) - _lam) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_QCD_BETA_2LOOP_ORACLE = (
    _oracle_preamble({"N_c": "positive=True", "N_f": "real=True"})
    + "_expected = (\n"
    + "    _osp.Rational(34, 3) * _N_c**2\n"
    + "    - _osp.Rational(10, 3) * _N_c * _N_f\n"
    + "    - ((_N_c**2 - 1) / _N_c) * _N_f\n"
    + ")\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"2-loop beta_1 mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_cand_expr.subs({_N_c: 3, _N_f: 0}) - 102) == 0\n"
    + "assert _osp.simplify(_cand_expr.subs({_N_c: 3, _N_f: 16}) + _osp.Rational(302, 3)) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_HOLOGRAPHIC_RT_CFT2_ORACLE = (
    _oracle_preamble(
        {
            "ell": "positive=True",
            "beta": "positive=True",
            "c": "positive=True",
            "eps": "positive=True",
        }
    )
    + "_expected = (_c / 3) * _osp.log((_beta / (_osp.pi * _eps)) * _osp.sinh(_osp.pi * _ell / _beta))\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"2D CFT RT entropy mismatch: {_cand_expr}"\n'
    + "_zero_t = _osp.limit(_cand_expr, _beta, _osp.oo)\n"
    + "assert _osp.simplify(_zero_t - (_c / 3) * _osp.log(_ell / _eps)) == 0\n"
    + "_thermal_slope = _osp.limit(_osp.diff(_cand_expr, _ell), _ell, _osp.oo)\n"
    + "assert _osp.simplify(_thermal_slope - _osp.pi * _c / (3 * _beta)) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_LUSCHER_STRING_ORACLE = (
    _oracle_preamble({"L": "positive=True", "sigma": "positive=True", "D": "real=True"})
    + "_expected = _sigma * _L * _osp.sqrt(1 - _osp.pi * (_D - 2) / (3 * _sigma * _L**2))\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Nambu-Goto Arvis energy mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_cand_expr.subs(_D, 2) - _sigma * _L) == 0\n"
    + "_invL = _osp.Symbol('_invL', positive=True)\n"
    + "_ser = _osp.series(_cand_expr.subs(_L, 1 / _invL), _invL, 0, 4).removeO()\n"
    + "assert _osp.simplify(_ser.coeff(_invL, 1) + _osp.pi * (_D - 2) / 6) == 0\n"
    + "assert _osp.simplify(_ser.coeff(_invL, 3) + _osp.pi**2 * (_D - 2)**2 / (72 * _sigma)) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_ANHARMONIC_E0_ORACLE = (
    "import math as _omath\n"
    "import numpy as _onp\n"
    "import sympy as _osp\n"
    "from scipy.linalg import eigvalsh as _oeigvalsh\n"
    "_cand_raw = RESULT_EXPR\n"
    "_cand_val = float(_cand_raw.evalf()) if isinstance(_cand_raw, _osp.Basic) else float(_cand_raw)\n"
    "_N_fock = 40\n"
    "_adag = _onp.zeros((_N_fock, _N_fock), dtype=float)\n"
    "for _n in range(1, _N_fock):\n"
    "    _adag[_n, _n - 1] = _omath.sqrt(_n)\n"
    "_a_op = _adag.T\n"
    "_x_op = (_a_op + _adag) / _omath.sqrt(2.0)\n"
    "_x4_op = _x_op @ _x_op @ _x_op @ _x_op\n"
    "_H_mat = _onp.diag(_onp.arange(_N_fock, dtype=float) + 0.5) + 0.5 * _x4_op\n"
    "_e0_ref = float(_oeigvalsh(_H_mat)[0])\n"
    'assert abs(_cand_val - _e0_ref) < 1e-4, f"Anharmonic E0 mismatch: {_cand_val} vs {_e0_ref}"\n'
    'print("ORACLE_PASS")\n'
)

_LANE_EMDEN_N3_ORACLE = (
    "import sympy as _osp\n"
    "from scipy.integrate import solve_ivp as _osolve_ivp\n"
    "_cand_raw = RESULT_EXPR\n"
    "_cand_val = float(_cand_raw.evalf()) if isinstance(_cand_raw, _osp.Basic) else float(_cand_raw)\n"
    "def _le_rhs(_xi, _y):\n"
    "    return [_y[1], -2.0 / _xi * _y[1] - _y[0]**3]\n"
    "def _le_zero(_xi, _y):\n"
    "    return _y[0]\n"
    "_le_zero.terminal = True\n"
    "_le_zero.direction = -1\n"
    "_xi0 = 1e-6\n"
    "_sol = _osolve_ivp(\n"
    "    _le_rhs,\n"
    "    (_xi0, 10.0),\n"
    "    [1.0 - _xi0**2 / 6.0, -_xi0 / 3.0],\n"
    "    events=_le_zero,\n"
    "    rtol=1e-10,\n"
    "    atol=1e-12,\n"
    ")\n"
    'assert len(_sol.t_events[0]) > 0, "Lane-Emden oracle failed to find root"\n'
    "_xi1_ref = float(_sol.t_events[0][0])\n"
    'assert abs(_cand_val - _xi1_ref) < 1e-3, f"Lane-Emden xi_1 mismatch: {_cand_val} vs {_xi1_ref}"\n'
    'print("ORACLE_PASS")\n'
)

_SCHWARZSCHILD_WKB_QNM_ORACLE = (
    "import cmath as _ocmath\n"
    "import math as _omath\n"
    "import sympy as _osp\n"
    "from scipy.optimize import minimize_scalar as _ominimize_scalar\n"
    "_cand_raw = RESULT_EXPR\n"
    "_cand_val = complex(_cand_raw.evalf()) if isinstance(_cand_raw, _osp.Basic) else complex(_cand_raw)\n"
    "_r = _osp.Symbol('_r_qnm', positive=True)\n"
    "_f = 1 - 2 / _r\n"
    "_V = _f * (6 / _r**2 - 6 / _r**3)\n"
    "_dV_drstar = _f * _osp.diff(_V, _r)\n"
    "_d2V_drstar2 = _f * _osp.diff(_dV_drstar, _r)\n"
    "_opt = _ominimize_scalar(\n"
    "    lambda _rv: -((1.0 - 2.0 / _rv) * (6.0 / _rv**2 - 6.0 / _rv**3)),\n"
    "    bounds=(2.1, 6.0),\n"
    "    method='bounded',\n"
    ")\n"
    "_r0 = float(_opt.x)\n"
    "_v0 = float(_V.subs(_r, _r0).evalf())\n"
    "_v0_pp = float(_d2V_drstar2.subs(_r, _r0).evalf())\n"
    "_omega_ref = complex(_ocmath.sqrt(_v0 - 0.5j * _omath.sqrt(-2.0 * _v0_pp)))\n"
    'assert _cand_val.imag < 0, f"QNM frequency must be damped (Im(omega) < 0): {_cand_val}"\n'
    'assert abs(_cand_val - _omega_ref) < 1e-3, f"WKB QNM mismatch: {_cand_val} vs {_omega_ref}"\n'
    'print("ORACLE_PASS")\n'
)


HARD_EVAL_CASES: dict[str, EvalCase] = {
    # ------------------------------------------------------------------
    # Tier 1: Graduate Qualifying-Exam Hard Symbolic Derivations
    # ------------------------------------------------------------------
    "kerr_isco_prograde_radius": EvalCase(
        case_id="kerr_isco_prograde_radius",
        title="Bardeen-Press-Teukolsky Prograde Kerr ISCO Radius",
        domain="General Relativity",
        difficulty="intermediate",
        tier="tier1_quals",
        problem=(
            "Derive the exact Bardeen-Press-Teukolsky prograde innermost stable circular "
            "orbit (ISCO) Boyer-Lindquist radius r_ISCO / M for a Kerr black hole as a "
            "function of dimensionless spin a_star = a / M in [0, 1]. Verify the "
            "Schwarzschild limit a_star = 0 (r_ISCO / M = 6), intermediate spin values "
            "(a_star = 0.5, 0.9), and the extremal prograde limit a_star -> 1^- (r_ISCO / M -> 1)."
        ),
        target_quantity="the prograde Kerr ISCO radius r_ISCO / M as a function of a_star",
        expected_symbols=["a_star"],
        oracle_sympy_code=_KERR_ISCO_ORACLE,
        criteria=[
            EvalCriterion(
                name="bpt_auxiliary_functions",
                description="References Bardeen-Press-Teukolsky Z_1 / Z_2 auxiliary functions or Schwarzschild/extremal limits",
                pattern=r"(Z_?1|Z_?2|Bardeen|Boyer-Lindquist|extremal|Schwarzschild)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|k-string|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Exact Prograde Kerr ISCO Radius via Bardeen-Press-Teukolsky Formula",
            "physical_regime": "Equatorial timelike geodesics in Kerr spacetime (0 <= a_star <= 1)",
            "assumptions": ["Boyer-Lindquist coordinates", "Prograde equatorial circular orbit", "G = c = 1"],
            "core_ansatz_latex": r"\frac{r_{\mathrm{ISCO}}}{M} = 3 + Z_2 - \sqrt{(3 - Z_1)(3 + Z_1 + 2 Z_2)}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Define the Bardeen-Press-Teukolsky auxiliary spin functions Z_1 and Z_2.",
                    "latex": r"Z_1 = 1 + (1 - a_*^2)^{1/3}\left[(1 + a_*)^{1/3} + (1 - a_*)^{1/3}\right], \quad Z_2 = \sqrt{3 a_*^2 + Z_1^2}",
                },
                {
                    "step_number": 2,
                    "statement": "Solve the marginal stability condition d^2 V_eff / dr^2 = 0 for the prograde root.",
                    "latex": r"\frac{r_{\mathrm{ISCO}}}{M} = 3 + Z_2 - \sqrt{(3 - Z_1)(3 + Z_1 + 2 Z_2)}",
                },
            ],
            "limiting_cases": ["a_star = 0 gives Schwarzschild r_ISCO/M = 6", "a_star -> 1^- gives r_ISCO/M = 1"],
            "falsifiable_prediction": "For a_star = 0.9, r_ISCO / M = 2.32088304.",
            "sympy_code": (
                "import sympy as sp\n"
                "a_star = sp.Symbol('a_star', real=True, nonnegative=True)\n"
                "Z1 = 1 + (1 - a_star**2)**sp.Rational(1, 3) * (\n"
                "    (1 + a_star)**sp.Rational(1, 3) + (1 - a_star)**sp.Rational(1, 3)\n"
                ")\n"
                "Z2 = sp.sqrt(3 * a_star**2 + Z1**2)\n"
                "RESULT_EXPR = 3 + Z2 - sp.sqrt((3 - Z1) * (3 + Z1 + 2 * Z2))\n"
                "assert abs(float(RESULT_EXPR.subs(a_star, 0).evalf()) - 6.0) < 1e-9\n"
                "assert abs(float(sp.limit(RESULT_EXPR, a_star, 1, dir='-').evalf()) - 1.0) < 1e-9\n"
            ),
        },
    ),
    "ising_2d_onsager_tc": EvalCase(
        case_id="ising_2d_onsager_tc",
        title="2D Square-Lattice Ising Onsager Critical Temperature",
        domain="Statistical Mechanics",
        difficulty="intermediate",
        tier="tier1_quals",
        problem=(
            "Derive the exact critical temperature T_c(J) of the ferromagnetic 2D square-lattice "
            "Ising model with nearest-neighbor coupling J > 0 (setting k_B = 1) using "
            "Kramers-Wannier duality and Onsager's exact solution. Verify the self-duality "
            "condition sinh(2 J / T_c) = 1 and evaluate T_c / J numerically."
        ),
        target_quantity="the exact 2D Ising critical temperature T_c(J) with k_B = 1",
        expected_symbols=["J"],
        oracle_sympy_code=_ISING_ONSAGER_ORACLE,
        criteria=[
            EvalCriterion(
                name="kramers_wannier_duality",
                description="References Kramers-Wannier duality or Onsager self-duality condition sinh(2J/T_c) = 1",
                pattern=r"(Kramers-Wannier|Onsager|self-dual|sinh\s*\()",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|k-string|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Exact 2D Square-Lattice Ising Critical Temperature via Kramers-Wannier Duality",
            "physical_regime": "Zero-field 2D square-lattice ferromagnetic Ising model",
            "assumptions": ["Isotropic nearest-neighbor coupling J > 0", "Boltzmann constant k_B = 1"],
            "core_ansatz_latex": r"T_c(J) = \frac{2 J}{\ln(1 + \sqrt{2})}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Map high- and low-temperature expansions via Kramers-Wannier duality sinh(2K) sinh(2K*) = 1.",
                    "latex": r"\sinh(2 K_c) = 1",
                },
                {
                    "step_number": 2,
                    "statement": "Invert the self-duality condition K_c = J / T_c to obtain Onsager's critical temperature.",
                    "latex": r"T_c(J) = \frac{2 J}{\ln(1 + \sqrt{2})}",
                },
            ],
            "limiting_cases": ["T_c(J) scales linearly with J", "T_c / J approx 2.2691853"],
            "falsifiable_prediction": "Specific heat diverges logarithmically at T_c / J = 2 / ln(1 + sqrt(2)).",
            "sympy_code": (
                "import sympy as sp\n"
                "J = sp.Symbol('J', positive=True)\n"
                "RESULT_EXPR = 2 * J / sp.log(1 + sp.sqrt(2))\n"
                "assert sp.simplify(sp.sinh(2 * J / RESULT_EXPR).rewrite(sp.exp) - 1) == 0\n"
            ),
        },
    ),
    "coleman_weinberg_scalar_potential": EvalCase(
        case_id="coleman_weinberg_scalar_potential",
        title="1-Loop Massless Scalar Coleman-Weinberg Effective Potential",
        domain="Quantum Field Theory",
        difficulty="intermediate",
        tier="tier1_quals",
        problem=(
            "Derive the 1-loop Coleman-Weinberg effective potential V_eff(phi, lam, mu) for a "
            "massless real scalar field in 3+1D with tree-level potential V_0(phi) = (lam / 4!) phi^4, "
            "renormalized at field scale phi = mu using the Coleman-Weinberg renormalization "
            "condition d^4 V_eff / d phi^4 |_{phi = mu} = lam. Verify that the renormalization "
            "condition holds identically."
        ),
        target_quantity="the 1-loop renormalized Coleman-Weinberg effective potential V_eff(phi, lam, mu)",
        expected_symbols=["phi", "lam", "mu"],
        oracle_sympy_code=_COLEMAN_WEINBERG_ORACLE,
        criteria=[
            EvalCriterion(
                name="renormalization_condition",
                description="References 1-loop effective potential, Coleman-Weinberg renormalization at phi = mu, or -25/6 finite constant",
                pattern=r"(Coleman-Weinberg|25\s*/\s*6|256|effective\s+potential|renormalization)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|k-string|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "One-Loop Coleman-Weinberg Potential for Massless phi^4 Theory",
            "physical_regime": "Perturbative 3+1D massless real scalar field theory",
            "assumptions": ["V_0 = lam * phi^4 / 24", "Renormalization condition V_eff''''(mu) = lam"],
            "core_ansatz_latex": r"V_{\mathrm{eff}}(\phi, \lambda, \mu) = \frac{\lambda}{24}\phi^4 + \frac{\lambda^2 \phi^4}{256\pi^2}\left(\ln\frac{\phi^2}{\mu^2} - \frac{25}{6}\right)",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Evaluate the 1-loop functional determinant with field-dependent mass M^2(phi) = lam * phi^2 / 2.",
                    "latex": r"V_1(\phi) = \frac{M^4(\phi)}{64\pi^2}\left(\ln\frac{M^2(\phi)}{\Lambda^2} - \frac{1}{2}\right)",
                },
                {
                    "step_number": 2,
                    "statement": "Fix the quartic counterterm via d^4 V_eff / d phi^4 |_{phi=mu} = lam, yielding the -25/6 constant.",
                    "latex": r"V_{\mathrm{eff}}(\phi, \lambda, \mu) = \frac{\lambda}{24}\phi^4 + \frac{\lambda^2 \phi^4}{256\pi^2}\left(\ln\frac{\phi^2}{\mu^2} - \frac{25}{6}\right)",
                },
            ],
            "limiting_cases": ["d^4 V_eff / d phi^4 |_{phi=mu} = lam", "Reduces to tree-level lam*phi^4/24 as lam -> 0"],
            "falsifiable_prediction": "Logarithmic running generates radiative corrections proportional to lam^2 / (256 pi^2).",
            "sympy_code": (
                "import sympy as sp\n"
                "phi, lam, mu = sp.symbols('phi lam mu', positive=True)\n"
                "RESULT_EXPR = (\n"
                "    lam * phi**4 / 24\n"
                "    + (lam**2 * phi**4 / (256 * sp.pi**2)) * (sp.log(phi**2 / mu**2) - sp.Rational(25, 6))\n"
                ")\n"
                "assert sp.simplify(sp.diff(RESULT_EXPR, phi, 4).subs(phi, mu) - lam) == 0\n"
            ),
        },
    ),
    # ------------------------------------------------------------------
    # Tier 2: Research-Frontier Exact Symbolic Results (arXiv-level)
    # ------------------------------------------------------------------
    "qcd_beta_2loop_caswell": EvalCase(
        case_id="qcd_beta_2loop_caswell",
        title="2-Loop SU(N_c) Yang-Mills Beta-Function Coefficient (Caswell-Jones)",
        domain="Gauge Theory & Renormalization Group",
        difficulty="frontier",
        tier="tier2_arxiv",
        problem=(
            "Derive the exact 2-loop beta-function coefficient beta_1(N_c, N_f) in the "
            "renormalization-group equation mu * dg/dmu = -(beta_0 / (4 pi)^2) g^3 - "
            "(beta_1 / (4 pi)^4) g^5 for an SU(N_c) Yang-Mills gauge theory coupled to N_f "
            "Dirac fermions in the fundamental representation (C_A = N_c, "
            "C_F = (N_c^2 - 1)/(2 N_c), T_F = 1/2). Verify pure SU(3) (N_f = 0) and the "
            "Banks-Zaks infrared fixed-point regime (N_c = 3, N_f = 16)."
        ),
        target_quantity="the 2-loop SU(N_c) Yang-Mills beta-function coefficient beta_1(N_c, N_f)",
        expected_symbols=["N_c", "N_f"],
        oracle_sympy_code=_QCD_BETA_2LOOP_ORACLE,
        criteria=[
            EvalCriterion(
                name="caswell_jones_invariants",
                description="References Casimir invariants C_A, C_F, T_F or Caswell-Jones / Banks-Zaks fixed point",
                pattern=r"(Caswell|Jones|Banks-Zaks|C_A|C_F|34\s*/\s*3|102)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|k-string|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Two-Loop SU(N_c) Yang-Mills Beta-Function Coefficient",
            "physical_regime": "Perturbative 3+1D SU(N_c) gauge theory with N_f fundamental Dirac flavors",
            "assumptions": ["C_A = N_c", "C_F = (N_c^2 - 1)/(2 N_c)", "T_F = 1/2"],
            "core_ansatz_latex": r"\beta_1(N_c, N_f) = \frac{34}{3} N_c^2 - \frac{10}{3} N_c N_f - \frac{N_c^2 - 1}{N_c} N_f",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Write the Caswell-Jones 2-loop coefficient in terms of group Casimirs C_A, C_F, and T_F.",
                    "latex": r"\beta_1 = \frac{34}{3} C_A^2 - \left(\frac{20}{3} C_A + 4 C_F\right) T_F N_f",
                },
                {
                    "step_number": 2,
                    "statement": "Substitute SU(N_c) fundamental invariants and check pure SU(3) (102) and Banks-Zaks (N_f = 16).",
                    "latex": r"\beta_1(N_c, N_f) = \frac{34}{3} N_c^2 - \frac{10}{3} N_c N_f - \frac{N_c^2 - 1}{N_c} N_f",
                },
            ],
            "limiting_cases": ["Pure SU(3) (N_f = 0) gives beta_1 = 102", "SU(3), N_f = 16 gives beta_1 = -302/3 < 0"],
            "falsifiable_prediction": "For N_c = 3 and N_f = 16, beta_0 = 1/3 > 0 while beta_1 = -302/3 < 0, yielding a perturbative Banks-Zaks IR fixed point.",
            "sympy_code": (
                "import sympy as sp\n"
                "N_c, N_f = sp.symbols('N_c N_f', positive=True)\n"
                "C_A = N_c\n"
                "C_F = (N_c**2 - 1) / (2 * N_c)\n"
                "T_F = sp.Rational(1, 2)\n"
                "RESULT_EXPR = sp.Rational(34, 3) * C_A**2 - (sp.Rational(20, 3) * C_A + 4 * C_F) * T_F * N_f\n"
                "assert sp.simplify(RESULT_EXPR.subs({N_c: 3, N_f: 0}) - 102) == 0\n"
                "assert sp.simplify(RESULT_EXPR.subs({N_c: 3, N_f: 16}) + sp.Rational(302, 3)) == 0\n"
            ),
        },
    ),
    "holographic_rt_interval_cft2": EvalCase(
        case_id="holographic_rt_interval_cft2",
        title="Finite-Temperature 2D CFT Ryu-Takayanagi / Calabrese-Cardy Entanglement Entropy",
        domain="Holography & Conformal Field Theory",
        difficulty="frontier",
        tier="tier2_arxiv",
        problem=(
            "Derive the exact entanglement entropy S(ell, beta, c, eps) of a single spatial "
            "interval of length ell in a 1+1D conformal field theory of central charge c at "
            "inverse temperature beta with UV cutoff eps, using either the holographic "
            "Ryu-Takayanagi geodesic length in a planar BTZ black brane or the Calabrese-Cardy "
            "conformal map. Verify both the zero-temperature vacuum limit beta -> infinity and "
            "the high-temperature extensive thermal entropy density slope dS/d ell as ell -> infinity."
        ),
        target_quantity="the finite-temperature 2D CFT entanglement entropy S(ell, beta, c, eps)",
        expected_symbols=["ell", "beta", "c", "eps"],
        oracle_sympy_code=_HOLOGRAPHIC_RT_CFT2_ORACLE,
        criteria=[
            EvalCriterion(
                name="holographic_or_cft_derivation",
                description="References Ryu-Takayanagi / BTZ geodesic or Calabrese-Cardy replica trick and thermal entropy density",
                pattern=r"(Ryu-Takayanagi|Calabrese-Cardy|BTZ|replica|thermal|sinh)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|k-string|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Finite-Temperature 2D CFT Entanglement Entropy via BTZ Ryu-Takayanagi Geodesic",
            "physical_regime": "1+1D CFT at finite temperature T = 1/beta dual to planar AdS_3 BTZ black brane",
            "assumptions": ["Central charge c = 3 L_AdS / (2 G_N)", "UV cutoff eps << ell, beta"],
            "core_ansatz_latex": r"S(\ell, \beta, c, \epsilon) = \frac{c}{3} \ln\left(\frac{\beta}{\pi \epsilon}\sinh\left(\frac{\pi \ell}{\beta}\right)\right)",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Map the thermal cylinder to the vacuum plane (Calabrese-Cardy) or compute the regulated BTZ geodesic length (Ryu-Takayanagi).",
                    "latex": r"S(\ell, \beta, c, \epsilon) = \frac{c}{3} \ln\left(\frac{\beta}{\pi \epsilon}\sinh\left(\frac{\pi \ell}{\beta}\right)\right)",
                },
                {
                    "step_number": 2,
                    "statement": "Verify vacuum limit beta -> infinity gives (c/3) ln(ell/eps) and large-ell slope gives thermal entropy density pi c / (3 beta).",
                    "latex": r"\lim_{\ell \to \infty} \frac{\partial S}{\partial \ell} = \frac{\pi c}{3 \beta}",
                },
            ],
            "limiting_cases": ["beta -> infinity gives (c/3) ln(ell/eps)", "ell >> beta gives extensive thermal entropy (pi c / (3 beta)) ell"],
            "falsifiable_prediction": "Entanglement entropy crosses over from logarithmic area law to extensive thermal volume law at ell ~ beta / pi.",
            "sympy_code": (
                "import sympy as sp\n"
                "ell, beta, c, eps = sp.symbols('ell beta c eps', positive=True)\n"
                "RESULT_EXPR = (c / 3) * sp.log((beta / (sp.pi * eps)) * sp.sinh(sp.pi * ell / beta))\n"
                "assert sp.simplify(sp.limit(RESULT_EXPR, beta, sp.oo) - (c / 3) * sp.log(ell / eps)) == 0\n"
                "assert sp.simplify(sp.limit(sp.diff(RESULT_EXPR, ell), ell, sp.oo) - sp.pi * c / (3 * beta)) == 0\n"
            ),
        },
    ),
    "qcd_luscher_effective_string_energy": EvalCase(
        case_id="qcd_luscher_effective_string_energy",
        title="Exact Nambu-Goto / Arvis Closed Confining String Ground-State Energy",
        domain="Non-Perturbative Gauge Theory & Effective String Theory",
        difficulty="frontier",
        tier="tier2_arxiv",
        problem=(
            "Derive the exact Nambu-Goto / Arvis ground-state energy E_0(L, sigma, D) of a "
            "closed confining flux tube (string) of circumference L and string tension sigma "
            "in D spacetime dimensions. Verify that D = 2 (no transverse Goldstone modes) "
            "reduces to E_0 = sigma * L, and that the large-L expansion reproduces both the "
            "universal Luscher term -pi*(D - 2)/(6 L) and the universal O(1/L^3) correction "
            "-pi^2*(D - 2)^2/(72 sigma L^3)."
        ),
        target_quantity="the exact Nambu-Goto / Arvis closed string ground-state energy E_0(L, sigma, D)",
        expected_symbols=["L", "sigma", "D"],
        oracle_sympy_code=_LUSCHER_STRING_ORACLE,
        criteria=[
            EvalCriterion(
                name="nambu_goto_luscher_physics",
                description="References Nambu-Goto / Arvis square-root spectrum, Luscher term, or D - 2 transverse modes",
                pattern=r"(Nambu-Goto|Arvis|L[uü]scher|transverse|Goldstone|D\s*-\s*2)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Nambu-Goto / Arvis Closed Confining String Ground-State Energy",
            "physical_regime": "Effective bosonic confining flux tube of length L in D spacetime dimensions",
            "assumptions": ["D - 2 transverse massless Goldstone modes", "String tension sigma > 0"],
            "core_ansatz_latex": r"E_0(L, \sigma, D) = \sigma L \sqrt{1 - \frac{\pi(D - 2)}{3 \sigma L^2}}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Quantize the Nambu-Goto action in light-cone gauge with D - 2 transverse modes and zeta(-1) = -1/12.",
                    "latex": r"E_0(L, \sigma, D) = \sigma L \sqrt{1 - \frac{\pi(D - 2)}{3 \sigma L^2}}",
                },
                {
                    "step_number": 2,
                    "statement": "Expand at large L to recover the universal Luscher -pi(D-2)/(6L) and O(1/L^3) terms.",
                    "latex": r"E_0(L) = \sigma L - \frac{\pi(D - 2)}{6 L} - \frac{\pi^2(D - 2)^2}{72 \sigma L^3} + O(L^{-5})",
                },
            ],
            "limiting_cases": ["D = 2 gives E_0 = sigma * L", "Large L gives universal Luscher correction -pi(D-2)/(6L)"],
            "falsifiable_prediction": "Lattice gauge theory torelon energies follow the Arvis square-root spectrum down to L ~ 1/sqrt(sigma).",
            "sympy_code": (
                "import sympy as sp\n"
                "L, sigma = sp.symbols('L sigma', positive=True)\n"
                "D = sp.Symbol('D', real=True)\n"
                "RESULT_EXPR = sigma * L * sp.sqrt(1 - sp.pi * (D - 2) / (3 * sigma * L**2))\n"
                "assert sp.simplify(RESULT_EXPR.subs(D, 2) - sigma * L) == 0\n"
                "u = sp.Symbol('u', positive=True)\n"
                "ser = sp.series(RESULT_EXPR.subs(L, 1 / u), u, 0, 4).removeO()\n"
                "assert sp.simplify(ser.coeff(u, 1) + sp.pi * (D - 2) / 6) == 0\n"
            ),
        },
    ),
    # ------------------------------------------------------------------
    # Tier 3: Numerical-Oracle Hard Problems (Non-Analytic / ODE / WKB)
    # ------------------------------------------------------------------
    "anharmonic_oscillator_e0_numeric": EvalCase(
        case_id="anharmonic_oscillator_e0_numeric",
        title="Quartic Anharmonic Oscillator Ground-State Energy (lambda = 0.5)",
        domain="Quantum Mechanics & Numerical Physics",
        difficulty="frontier",
        tier="tier3_numeric",
        problem=(
            "Compute the ground-state energy eigenvalue E_0 of the 1D quartic anharmonic "
            "oscillator Hamiltonian H = -(1/2) d^2/dx^2 + (1/2) x^2 + (1/2) x^4 "
            "(quartic coupling lambda = 0.5, hbar = m = omega = 1) to at least 4 decimal "
            "places using a converged numerical method (such as harmonic-oscillator Fock-basis "
            "matrix diagonalization)."
        ),
        target_quantity="the numerical ground-state energy E_0 of H = -1/2 d^2/dx^2 + 1/2 x^2 + 1/2 x^4",
        expected_symbols=[],
        oracle_sympy_code=_ANHARMONIC_E0_ORACLE,
        criteria=[
            EvalCriterion(
                name="variational_or_diagonalization",
                description="Discusses Fock-basis diagonalization, Rayleigh-Ritz variational bound, or non-perturbative convergence",
                pattern=r"(Fock|diagonaliz|eigenval|variational|0\.696|anharmonic)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|k-string|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Fock-Basis Diagonalization of the Quartic Anharmonic Oscillator",
            "physical_regime": "1D non-perturbative quartic anharmonic oscillator at lambda = 0.5",
            "assumptions": ["hbar = m = omega = 1", "Truncated harmonic-oscillator Fock basis N = 40"],
            "core_ansatz_latex": r"E_0(\lambda = 0.5) \approx 0.69617582",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Construct ladder operators a, a^dag and position operator x = (a + a^dag)/sqrt(2) in an N = 40 Fock basis.",
                    "latex": r"H = \left(a^\dagger a + \frac{1}{2}\right) + \frac{1}{2}\left(\frac{a + a^\dagger}{\sqrt{2}}\right)^4",
                },
                {
                    "step_number": 2,
                    "statement": "Diagonalize H via scipy.linalg.eigvalsh and verify convergence against N = 30.",
                    "latex": r"E_0 = 0.6961758207\dots",
                },
            ],
            "limiting_cases": ["E_0 > 0.5 (strictly above harmonic ground state by variational theorem)"],
            "falsifiable_prediction": "The ground-state energy is E_0 = 0.69617582 to 8 digits.",
            "sympy_code": (
                "import math\n"
                "import numpy as np\n"
                "from scipy.linalg import eigvalsh\n"
                "N = 40\n"
                "adag = np.zeros((N, N), dtype=float)\n"
                "for n in range(1, N):\n"
                "    adag[n, n - 1] = math.sqrt(n)\n"
                "x = (adag.T + adag) / math.sqrt(2.0)\n"
                "H = np.diag(np.arange(N, dtype=float) + 0.5) + 0.5 * (x @ x @ x @ x)\n"
                "RESULT_EXPR = float(eigvalsh(H)[0])\n"
                "assert 0.5 < RESULT_EXPR < 0.75\n"
            ),
        },
    ),
    "lane_emden_n3_eddington_root": EvalCase(
        case_id="lane_emden_n3_eddington_root",
        title="Eddington n=3 Lane-Emden Polytrope First Positive Root xi_1",
        domain="Astrophysics & Stellar Structure",
        difficulty="frontier",
        tier="tier3_numeric",
        problem=(
            "Compute the first positive root xi_1 (dimensionless stellar radius) of the "
            "n = 3 Lane-Emden polytropic stellar structure ODE "
            "theta''(xi) + (2 / xi) theta'(xi) + theta(xi)^3 = 0 with central boundary "
            "conditions theta(0) = 1 and theta'(0) = 0 to at least 3 decimal places."
        ),
        target_quantity="the first positive root xi_1 of the n = 3 Lane-Emden equation",
        expected_symbols=[],
        oracle_sympy_code=_LANE_EMDEN_N3_ORACLE,
        criteria=[
            EvalCriterion(
                name="polytrope_stellar_context",
                description="References Lane-Emden ODE, Eddington n = 3 polytrope, Taylor expansion near origin, or xi_1 approx 6.897",
                pattern=r"(Lane-Emden|Eddington|polytrop|Taylor|6\.89[67])",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|k-string|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Numerical Integration of the n=3 Eddington Lane-Emden Polytrope",
            "physical_regime": "Relativistic degenerate / radiation-dominated n = 3 polytropic star",
            "assumptions": ["Spherical hydrostatic equilibrium", "Regular center theta(0) = 1, theta'(0) = 0"],
            "core_ansatz_latex": r"\xi_1(n = 3) \approx 6.8968486",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Remove the coordinate singularity at xi = 0 using the Taylor start theta(xi_0) = 1 - xi_0^2/6, theta'(xi_0) = -xi_0/3.",
                    "latex": r"\theta(\xi) = 1 - \frac{\xi^2}{6} + \frac{\xi^4}{40} + O(\xi^6)",
                },
                {
                    "step_number": 2,
                    "statement": "Integrate the first-order system with scipy.integrate.solve_ivp and detect the first zero crossing theta(xi_1) = 0.",
                    "latex": r"\xi_1 = 6.896848619\dots",
                },
            ],
            "limiting_cases": ["xi_1(n=3) lies between analytic roots xi_1(n=1) = pi and xi_1(n=5) = infinity"],
            "falsifiable_prediction": "The surface of the n = 3 Eddington polytrope occurs at xi_1 = 6.89685.",
            "sympy_code": (
                "from scipy.integrate import solve_ivp\n"
                "def rhs(xi, y):\n"
                "    return [y[1], -2.0 / xi * y[1] - y[0]**3]\n"
                "def zero_event(xi, y):\n"
                "    return y[0]\n"
                "zero_event.terminal = True\n"
                "zero_event.direction = -1\n"
                "xi0 = 1e-6\n"
                "sol = solve_ivp(rhs, (xi0, 10.0), [1.0 - xi0**2 / 6.0, -xi0 / 3.0], events=zero_event, rtol=1e-10, atol=1e-12)\n"
                "RESULT_EXPR = float(sol.t_events[0][0])\n"
                "assert 6.8 < RESULT_EXPR < 7.0\n"
            ),
        },
    ),
    "schwarzschild_wkb_qnm_l2": EvalCase(
        case_id="schwarzschild_wkb_qnm_l2",
        title="Schwarzschild l=2 Fundamental Gravitational QNM Frequency (1st-Order WKB)",
        domain="Black Hole Perturbation Theory & Gravitational Waves",
        difficulty="frontier",
        tier="tier3_numeric",
        problem=(
            "Compute the complex 1st-order Schutz-Will WKB fundamental (l = 2, n = 0) "
            "axial gravitational quasinormal mode frequency omega = omega_R - i * omega_I "
            "(with omega_R > 0 and omega_I > 0) for a unit-mass (M = 1) Schwarzschild black "
            "hole governed by the Regge-Wheeler potential V_2(r) = (1 - 2/r)(6/r^2 - 6/r^3) "
            "in tortoise coordinate dr_*/dr = (1 - 2/r)^(-1). Use the 1st-order WKB relation "
            "omega^2 = V_0 - i (n + 1/2) sqrt(-2 V_0'') evaluated at the potential peak r_0."
        ),
        target_quantity="the complex 1st-order Schutz-Will WKB QNM frequency omega = omega_R - i omega_I for l=2, n=0, M=1",
        expected_symbols=[],
        oracle_sympy_code=_SCHWARZSCHILD_WKB_QNM_ORACLE,
        criteria=[
            EvalCriterion(
                name="wkb_regge_wheeler",
                description="References Regge-Wheeler potential, tortoise coordinate r_*, or Schutz-Will WKB formula",
                pattern=r"(Regge-Wheeler|Schutz-Will|WKB|tortoise|quasinormal|QNM)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string or Page-curve blueprint terms",
                pattern=r"(Douglas-Shenker|k-string|Page curve)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "First-Order Schutz-Will WKB Fundamental l=2 Schwarzschild QNM",
            "physical_regime": "Linear axial gravitational perturbations of an M = 1 Schwarzschild black hole",
            "assumptions": ["G = c = M = 1", "Regge-Wheeler potential V_2(r) = (1 - 2/r)(6/r^2 - 6/r^3)", "1st-order WKB n = 0"],
            "core_ansatz_latex": r"\omega_{2,0}^{\mathrm{WKB}} \approx 0.39885 - 0.08829\,i",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Locate the peak r_0 approx 3.28078 of the Regge-Wheeler potential V_2(r).",
                    "latex": r"V_2(r) = \left(1 - \frac{2}{r}\right)\left(\frac{6}{r^2} - \frac{6}{r^3}\right)",
                },
                {
                    "step_number": 2,
                    "statement": "Evaluate d^2 V_2 / dr_*^2 at r_0 via d/dr_* = (1 - 2/r) d/dr and apply the 1st-order Schutz-Will WKB formula.",
                    "latex": r"\omega = \sqrt{V_0 - \frac{i}{2}\sqrt{-2 V_0''}} \approx 0.39885 - 0.08829\,i",
                },
            ],
            "limiting_cases": ["Im(omega) < 0 ensures exponentially damped ringdown", "Peak r_0 lies just outside the photon sphere r = 3M"],
            "falsifiable_prediction": "1st-order WKB yields M * omega = 0.39885 - 0.08829 i for the l = 2, n = 0 mode.",
            "sympy_code": (
                "import cmath\n"
                "import math\n"
                "import sympy as sp\n"
                "from scipy.optimize import minimize_scalar\n"
                "r = sp.Symbol('r', positive=True)\n"
                "f = 1 - 2 / r\n"
                "V = f * (6 / r**2 - 6 / r**3)\n"
                "d2V = f * sp.diff(f * sp.diff(V, r), r)\n"
                "opt = minimize_scalar(lambda rv: -((1.0 - 2.0 / rv) * (6.0 / rv**2 - 6.0 / rv**3)), bounds=(2.1, 6.0), method='bounded')\n"
                "r0 = float(opt.x)\n"
                "v0 = float(V.subs(r, r0).evalf())\n"
                "v0_pp = float(d2V.subs(r, r0).evalf())\n"
                "RESULT_EXPR = complex(cmath.sqrt(v0 - 0.5j * math.sqrt(-2.0 * v0_pp)))\n"
                "assert RESULT_EXPR.real > 0.3 and RESULT_EXPR.imag < 0.0\n"
            ),
        },
    ),
}
