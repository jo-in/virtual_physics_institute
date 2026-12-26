"""Curated theoretical physics benchmark cases with independent SymPy ground-truth oracles."""

from __future__ import annotations

from agentic_science_core.evals.schemas import EvalCase, EvalCriterion


def _oracle_preamble(symbol_specs: dict[str, str]) -> str:
    """Build AST-safe SymPy preamble that binds & normalizes candidate RESULT_EXPR by symbol name."""
    sym_lines = ",\n    ".join(
        f'"{name}": _osp.Symbol("{name}", {assumptions})'
        for name, assumptions in symbol_specs.items()
    )
    var_lines = "\n".join(
        f'_{name} = _oracle_syms["{name}"]' for name in symbol_specs
    )
    return (
        "import sympy as _osp\n"
        "_oracle_syms = {\n"
        f"    {sym_lines},\n"
        "}\n"
        f"{var_lines}\n"
        "_cand_raw = RESULT_EXPR\n"
        "if isinstance(_cand_raw, int):\n"
        "    _cand_expr = _osp.Integer(_cand_raw)\n"
        "elif isinstance(_cand_raw, float):\n"
        "    _cand_expr = _osp.Float(_cand_raw)\n"
        "else:\n"
        "    _cand_expr = _cand_raw\n"
        'assert isinstance(_cand_expr, _osp.Basic), "RESULT_EXPR must be a SymPy expression or number"\n'
        "_sym_map = {_s: _oracle_syms[_s.name] for _s in _cand_expr.free_symbols if _s.name in _oracle_syms}\n"
        "_cand_expr = _cand_expr.xreplace(_sym_map)\n"
        "assert _cand_expr.free_symbols.issubset(set(_oracle_syms.values())), (\n"
        '    f"Unexpected free symbols in RESULT_EXPR: {sorted(str(s) for s in _cand_expr.free_symbols)}"\n'
        ")\n"
    )


_CASIMIR_ORACLE = (
    _oracle_preamble({"a": "positive=True"})
    + "_expected = -_osp.pi**2 / (720 * _a**3)\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Casimir mismatch: {_cand_expr}"\n'
    + "_pressure = -_osp.diff(_cand_expr, _a)\n"
    + "assert _osp.simplify(_pressure + _osp.pi**2 / (240 * _a**4)) == 0\n"
    + "assert _osp.limit(_cand_expr, _a, _osp.oo) == 0\n"
    + "assert float(_cand_expr.subs(_a, 1).evalf()) < 0\n"
    + 'print("ORACLE_PASS")\n'
)

_HAWKING_ORACLE = (
    _oracle_preamble({"G": "positive=True", "M": "positive=True"})
    + "_expected = 1 / (8 * _osp.pi * _G * _M)\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Hawking T_H mismatch: {_cand_expr}"\n'
    + "assert float(_cand_expr.subs({_G: 1, _M: 1}).evalf()) > 0\n"
    + "assert _osp.simplify(_osp.diff(_osp.log(_cand_expr), _M) + 1 / _M) == 0\n"
    + "_S_bh = 4 * _osp.pi * _G * _M**2\n"
    + "assert _osp.simplify(1 / _osp.diff(_S_bh, _M) - _cand_expr) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_YANG_MILLS_BETA_ORACLE = (
    _oracle_preamble({"N_c": "positive=True", "N_f": "real=True"})
    + "_expected = (11 * _N_c - 2 * _N_f) / 3\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"beta_0 mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_cand_expr.subs({_N_c: 3, _N_f: 0}) - 11) == 0\n"
    + "assert _osp.simplify(_cand_expr.subs({_N_c: 3, _N_f: _osp.Rational(33, 2)})) == 0\n"
    + "assert float(_cand_expr.subs({_N_c: 3, _N_f: 16}).evalf()) > 0\n"
    + "assert float(_cand_expr.subs({_N_c: 3, _N_f: 17}).evalf()) < 0\n"
    + 'print("ORACLE_PASS")\n'
)

_K_STRING_SINE_ORACLE = (
    _oracle_preamble({"k": "positive=True", "N": "positive=True"})
    + "_expected = _osp.sin(_osp.pi * _k / _N) / _osp.sin(_osp.pi / _N)\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"k-string sine law mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_cand_expr - _cand_expr.subs(_k, _N - _k)) == 0\n"
    + "assert _osp.simplify(_cand_expr.subs(_k, 1) - 1) == 0\n"
    + "assert _osp.simplify(_cand_expr.subs(_k, _N)) == 0\n"
    + "_k2 = _cand_expr.subs(_k, 2)\n"
    + "assert _osp.limit(_k2, _N, _osp.oo) == 2\n"
    + "_ser = _osp.series((_k2 / 2).subs(_N, 1 / _osp.Symbol('_invN', positive=True)), _osp.Symbol('_invN', positive=True), 0, 3).removeO()\n"
    + "assert _osp.simplify(_ser.coeff(_osp.Symbol('_invN', positive=True), 1)) == 0\n"
    + "assert _osp.simplify(_ser.coeff(_osp.Symbol('_invN', positive=True), 2) + _osp.pi**2 / 2) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_PAGE_CURVE_ORACLE = (
    _oracle_preamble({"c_r": "positive=True"})
    + "_expected = 1 - (_c_r / (1 + _c_r))**_osp.Rational(3, 2)\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Page turnover mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_cand_expr.subs(_c_r, 1) - (1 - 1 / (2 * _osp.sqrt(2)))) == 0\n"
    + "assert _osp.limit(_cand_expr, _c_r, 0, dir='+') == 1\n"
    + "assert _osp.limit(_cand_expr, _c_r, _osp.oo) == 0\n"
    + "_val = float(_cand_expr.subs(_c_r, _osp.Rational(148, 100)).evalf())\n"
    + "assert 0.0 < _val < 1.0\n"
    + 'print("ORACLE_PASS")\n'
)

_KLEIN_GORDON_ORACLE = (
    _oracle_preamble({"k": "positive=True", "m": "positive=True"})
    + "_expected = _k / _osp.sqrt(_k**2 + _m**2)\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Group velocity mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_cand_expr.subs({_k: 3, _m: 4}) - _osp.Rational(3, 5)) == 0\n"
    + "assert _osp.limit(_cand_expr, _k, _osp.oo) == 1\n"
    + "assert _osp.limit(_cand_expr / (_k / _m), _k, 0, dir='+') == 1\n"
    + "_vp = _osp.sqrt(_k**2 + _m**2) / _k\n"
    + "assert _osp.simplify(_vp * _cand_expr - 1) == 0\n"
    + 'print("ORACLE_PASS")\n'
)


EVAL_CASES: dict[str, EvalCase] = {
    "casimir_plates_3d": EvalCase(
        case_id="casimir_plates_3d",
        title="3+1D Parallel-Plate Casimir Vacuum Energy",
        domain="Quantum Field Theory",
        difficulty="foundational",
        problem=(
            "Derive the Casimir vacuum energy per unit area E(a) between two perfectly "
            "conducting parallel plates separated by distance a in 3+1D in natural units "
            "(hbar = c = 1). Verify the attractive Casimir pressure F/A = -dE/da and the "
            "vanishing large-separation limit a -> infinity."
        ),
        target_quantity="the Casimir energy per unit area E(a) in natural units (hbar = c = 1)",
        expected_symbols=["a"],
        oracle_sympy_code=_CASIMIR_ORACLE,
        criteria=[
            EvalCriterion(
                name="regularization_method",
                description="References zeta regularization (zeta(-3) = 1/120) or Euler-Maclaurin subtraction",
                pattern=r"(zeta|euler[\s-]*maclaurin|1/120|120)",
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
            "title": "Zeta-Regularized 3+1D Casimir Cavity Energy",
            "physical_regime": "Free 3+1D electromagnetic field between parallel PEC plates",
            "assumptions": ["Perfectly conducting plates at separation a", "Natural units hbar = c = 1"],
            "core_ansatz_latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Quantize transverse waveguide modes between conducting plates.",
                    "latex": r"\omega_{n, k_\perp} = \sqrt{k_\perp^2 + (n\pi / a)^2}",
                },
                {
                    "step_number": 2,
                    "statement": "Apply analytic zeta regularization with zeta(-3) = 1/120.",
                    "latex": r"\mathcal{E}(a) = -\frac{\pi^2}{720 a^3}",
                },
            ],
            "limiting_cases": ["E(a) -> 0 as a -> infinity"],
            "falsifiable_prediction": "Attractive pressure F/A = -pi^2 / (240 a^4).",
            "sympy_code": (
                "import sympy as sp\n"
                "a = sp.Symbol('a', positive=True)\n"
                "RESULT_EXPR = -sp.pi**2 / (720 * a**3)\n"
                "assert sp.zeta(-3) == sp.Rational(1, 120)\n"
                "assert sp.simplify(-sp.diff(RESULT_EXPR, a) + sp.pi**2 / (240 * a**4)) == 0\n"
                "assert sp.limit(RESULT_EXPR, a, sp.oo) == 0\n"
            ),
        },
    ),
    "hawking_temperature_schwarzschild": EvalCase(
        case_id="hawking_temperature_schwarzschild",
        title="Schwarzschild Hawking Temperature & First Law",
        domain="Black Hole Thermodynamics",
        difficulty="foundational",
        problem=(
            "Derive the Hawking temperature T_H(G, M) of a 3+1D Schwarzschild black hole "
            "of mass M in natural units (hbar = c = k_B = 1), keeping Newton's constant G "
            "explicit. Verify consistency with the first law dM = T_H dS_BH where "
            "S_BH = 4 pi G M^2."
        ),
        target_quantity="the Schwarzschild Hawking temperature T_H(G, M) in natural units",
        expected_symbols=["G", "M"],
        oracle_sympy_code=_HAWKING_ORACLE,
        criteria=[
            EvalCriterion(
                name="surface_gravity_or_euclidean",
                description="References surface gravity kappa = 1/(4GM) or Euclidean periodicity beta = 8 pi G M",
                pattern=r"(surface gravity|kappa|euclidean|periodicity|8\\?\s*pi|4\s*G\s*M)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="no_blueprint_bleed",
                description="Must not bleed preset k-string blueprint terms",
                pattern=r"(Douglas-Shenker|k-string)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Euclidean Periodicity Derivation of Schwarzschild Hawking Temperature",
            "physical_regime": "3+1D semiclassical Schwarzschild horizon",
            "assumptions": ["Static spherically symmetric vacuum metric", "Natural units hbar = c = k_B = 1"],
            "core_ansatz_latex": r"T_H = \frac{1}{8\pi G M}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Compute surface gravity kappa = 1/(4 G M) at r_s = 2 G M.",
                    "latex": r"\kappa = \frac{1}{4 G M}",
                },
                {
                    "step_number": 2,
                    "statement": "Eliminate the conical singularity in Euclidean time with periodicity beta = 8 pi G M.",
                    "latex": r"T_H = \frac{\kappa}{2\pi} = \frac{1}{8\pi G M}",
                },
            ],
            "limiting_cases": ["T_H -> 0 as M -> infinity"],
            "falsifiable_prediction": "Thermal Hawking spectrum with temperature T_H = 1/(8 pi G M).",
            "sympy_code": (
                "import sympy as sp\n"
                "G, M = sp.symbols('G M', positive=True)\n"
                "RESULT_EXPR = 1 / (8 * sp.pi * G * M)\n"
                "S_bh = 4 * sp.pi * G * M**2\n"
                "assert sp.simplify(1 / sp.diff(S_bh, M) - RESULT_EXPR) == 0\n"
            ),
        },
    ),
    "yang_mills_beta_1loop": EvalCase(
        case_id="yang_mills_beta_1loop",
        title="1-Loop SU(N_c) Yang-Mills Beta-Function Coefficient",
        domain="Gauge Theory & Renormalization Group",
        difficulty="intermediate",
        problem=(
            "Derive the 1-loop beta-function coefficient beta_0 in the renormalization-group "
            "equation mu * dg/dmu = -(beta_0 / (4 pi)^2) * g^3 for an SU(N_c) Yang-Mills gauge "
            "theory coupled to N_f Dirac fermions in the fundamental representation "
            "(C_A = N_c, T_F = 1/2). Identify the asymptotic freedom threshold."
        ),
        target_quantity="the 1-loop beta-function coefficient beta_0(N_c, N_f)",
        expected_symbols=["N_c", "N_f"],
        oracle_sympy_code=_YANG_MILLS_BETA_ORACLE,
        criteria=[
            EvalCriterion(
                name="asymptotic_freedom",
                description="Discusses asymptotic freedom condition N_f < (11/2) N_c",
                pattern=r"(asymptotic\s+freedom|11\s*/\s*2|16\.5|33\s*/\s*2)",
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
            "title": "One-Loop SU(N_c) Yang-Mills Beta Function",
            "physical_regime": "Perturbative 3+1D non-Abelian gauge theory with N_f fundamental Dirac fermions",
            "assumptions": ["C_A = N_c", "T_F = 1/2 for fundamental Dirac fermions"],
            "core_ansatz_latex": r"\beta_0 = \frac{11 N_c - 2 N_f}{3}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Combine gluon/ghost antiscreening (11/3 C_A) and fermion screening (-4/3 T_F N_f).",
                    "latex": r"\beta_0 = \frac{11}{3} C_A - \frac{4}{3} T_F N_f",
                },
                {
                    "step_number": 2,
                    "statement": "Substitute C_A = N_c and T_F = 1/2 to find asymptotic freedom for N_f < 11 N_c / 2.",
                    "latex": r"\beta_0 = \frac{11 N_c - 2 N_f}{3}",
                },
            ],
            "limiting_cases": ["Pure SU(3) (N_f = 0) gives beta_0 = 11", "Conformal edge at N_f = 33/2 for N_c = 3"],
            "falsifiable_prediction": "Running coupling decreases logarithmically at high energies when N_f < 11 N_c / 2.",
            "sympy_code": (
                "import sympy as sp\n"
                "N_c, N_f = sp.symbols('N_c N_f', positive=True)\n"
                "RESULT_EXPR = (11 * N_c - 2 * N_f) / 3\n"
                "assert RESULT_EXPR.subs({N_c: 3, N_f: 0}) == 11\n"
                "assert RESULT_EXPR.subs({N_c: 3, N_f: sp.Rational(33, 2)}) == 0\n"
            ),
        },
    ),
    "k_string_sine_law_scaling": EvalCase(
        case_id="k_string_sine_law_scaling",
        title="SU(N) Confining k-String Sine-Law Ratio & Large-N Expansion",
        domain="Non-Perturbative Gauge Theory",
        difficulty="intermediate",
        problem=(
            "Derive the sine-law confining k-string tension ratio R(k, N) = sigma_k / sigma_1 "
            "for antisymmetric k-strings in SU(N) gauge theory. Verify exact N-ality charge "
            "conjugation symmetry R(k, N) = R(N - k, N), normalization R(1, N) = 1, vanishing "
            "at k = N, and O(1/N^2) planar large-N corrections."
        ),
        target_quantity="the sine-law k-string tension ratio sigma_k / sigma_1 as a function of k and N",
        expected_symbols=["k", "N"],
        oracle_sympy_code=_K_STRING_SINE_ORACLE,
        criteria=[
            EvalCriterion(
                name="n_ality_symmetry",
                description="Mentions N-ality or charge conjugation symmetry k -> N - k",
                pattern=r"(n-?ality|charge\s+conjugation|N\s*-\s*k)",
                required=False,
                weight=0.5,
            ),
            EvalCriterion(
                name="large_n_scaling",
                description="Mentions O(1/N^2) large-N planar correction",
                pattern=r"(1\s*/\s*N\^?2|1\s*/\s*N\*\*2|N\^\{?-2\}?)",
                required=False,
                weight=0.5,
            ),
        ],
        smoke_payload={
            "title": "Sine-Law k-String Tension Ratio in SU(N)",
            "physical_regime": "Confining flux tubes in SU(N) gauge theory at large N",
            "assumptions": ["Exact N-ality invariance sigma_k = sigma_{N-k}", "Planar O(1/N^2) corrections"],
            "core_ansatz_latex": r"\frac{\sigma_k}{\sigma_1} = \frac{\sin(\pi k / N)}{\sin(\pi / N)}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Formulate the sine-law ratio preserving N-ality charge conjugation k -> N - k.",
                    "latex": r"R(k, N) = \frac{\sin(\pi k / N)}{\sin(\pi / N)}",
                },
                {
                    "step_number": 2,
                    "statement": "Expand at fixed k and large N to show leading O(1/N^2) corrections.",
                    "latex": r"\frac{R(k, N)}{k} = 1 - \frac{\pi^2(k^2 - 1)}{6 N^2} + O(N^{-4})",
                },
            ],
            "limiting_cases": ["R(1, N) = 1", "R(N, N) = 0", "R(k, N) -> k as N -> infinity"],
            "falsifiable_prediction": "For SU(4), sigma_2 / sigma_1 = sqrt(2).",
            "sympy_code": (
                "import sympy as sp\n"
                "k, N = sp.symbols('k N', positive=True)\n"
                "RESULT_EXPR = sp.sin(sp.pi * k / N) / sp.sin(sp.pi / N)\n"
                "assert sp.simplify(RESULT_EXPR - RESULT_EXPR.subs(k, N - k)) == 0\n"
                "assert sp.simplify(RESULT_EXPR.subs(k, 1) - 1) == 0\n"
            ),
        },
    ),
    "page_curve_turnover": EvalCase(
        case_id="page_curve_turnover",
        title="Evaporating Schwarzschild Page Time Fraction",
        domain="Quantum Gravity & Black Hole Information",
        difficulty="intermediate",
        problem=(
            "Consider an evaporating 3+1D Schwarzschild black hole whose Bekenstein-Hawking "
            "entropy decays as S_BH(x) = S_0 (1 - x)^(2/3) as a function of dimensionless time "
            "x = t / t_evap in [0, 1]. Assume the coarse-grained thermal Hawking radiation "
            "entropy grows as S_rad_th(x) = c_r * S_0 * (1 - (1 - x)^(2/3)) with positive "
            "species-dependent constant c_r > 0. Derive the exact Page time fraction "
            "x_P = t_Page / t_evap where S_rad_th(x_P) = S_BH(x_P) and verify unitary turnover."
        ),
        target_quantity="the exact Page time fraction x_P = t_Page / t_evap in terms of c_r",
        expected_symbols=["c_r"],
        oracle_sympy_code=_PAGE_CURVE_ORACLE,
        criteria=[
            EvalCriterion(
                name="unitarity_and_entropy",
                description="References Bekenstein-Hawking entropy and unitary Page curve turnover",
                pattern=r"(bekenstein|S_\{?BH\}?|unitar|t_\{?evap\}?|min\()",
                required=False,
                weight=0.5,
            ),
        ],
        smoke_payload={
            "title": "Exact Page Turnover Fraction for Evaporating Schwarzschild Black Hole",
            "physical_regime": "Unitary semiclassical Schwarzschild evaporation",
            "assumptions": ["S_BH(x) = S_0 (1 - x)^(2/3)", "S_rad_th(x) = c_r S_0 (1 - (1 - x)^(2/3))"],
            "core_ansatz_latex": r"x_P = 1 - \left(\frac{c_r}{1 + c_r}\right)^{3/2}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Equate S_rad_th(x_P) and Bekenstein-Hawking entropy S_BH(x_P).",
                    "latex": r"c_r \left(1 - (1 - x_P)^{2/3}\right) = (1 - x_P)^{2/3}",
                },
                {
                    "step_number": 2,
                    "statement": "Solve for x_P = t_Page / t_evap to obtain unitary Page curve turnover.",
                    "latex": r"x_P = 1 - \left(\frac{c_r}{1 + c_r}\right)^{3/2}",
                },
            ],
            "limiting_cases": ["x_P -> 1 as c_r -> 0+", "x_P -> 0 as c_r -> infinity"],
            "falsifiable_prediction": "For c_r = 1.48, Page transition occurs at t_Page / t_evap approx 0.538.",
            "sympy_code": (
                "import sympy as sp\n"
                "c_r = sp.Symbol('c_r', positive=True)\n"
                "RESULT_EXPR = 1 - (c_r / (1 + c_r))**sp.Rational(3, 2)\n"
                "assert sp.limit(RESULT_EXPR, c_r, 0, dir='+') == 1\n"
                "assert sp.limit(RESULT_EXPR, c_r, sp.oo) == 0\n"
            ),
        },
    ),
    "klein_gordon_dispersion_group_velocity": EvalCase(
        case_id="klein_gordon_dispersion_group_velocity",
        title="Relativistic Klein-Gordon Group Velocity & Causality",
        domain="Relativistic Field Theory",
        difficulty="foundational",
        problem=(
            "For a massive real scalar field in 3+1D obeying the Klein-Gordon equation "
            "(Box + m^2) phi = 0 in natural units (hbar = c = 1), derive the positive-frequency "
            "dispersion relation omega(k) and the group velocity v_g(k, m) = d omega / dk for "
            "wavenumber k > 0 and mass m > 0. Verify subluminal causality (v_g < 1), the "
            "non-relativistic limit k << m, and the phase-group product v_p * v_g = 1."
        ),
        target_quantity="the group velocity v_g(k, m) = d omega / dk in natural units",
        expected_symbols=["k", "m"],
        oracle_sympy_code=_KLEIN_GORDON_ORACLE,
        criteria=[
            EvalCriterion(
                name="dispersion_and_causality",
                description="Mentions dispersion relation omega^2 = k^2 + m^2 and subluminal causality",
                pattern=r"(dispersion|causality|subluminal|k\^2\s*\+\s*m\^2)",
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
            "title": "Klein-Gordon Dispersion Relation and Subluminal Group Velocity",
            "physical_regime": "Free massive relativistic scalar field in 3+1D Minkowski spacetime",
            "assumptions": ["Natural units hbar = c = 1", "k > 0, m > 0"],
            "core_ansatz_latex": r"v_g(k, m) = \frac{k}{\sqrt{k^2 + m^2}}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Insert plane-wave ansatz into (Box + m^2) phi = 0 to get dispersion omega^2 = k^2 + m^2.",
                    "latex": r"\omega(k) = \sqrt{k^2 + m^2}",
                },
                {
                    "step_number": 2,
                    "statement": "Differentiate omega(k) with respect to k and verify subluminal causality v_g < 1.",
                    "latex": r"v_g(k, m) = \frac{\partial \omega}{\partial k} = \frac{k}{\sqrt{k^2 + m^2}}",
                },
            ],
            "limiting_cases": ["v_g -> k/m for k << m", "v_g -> 1 as k -> infinity"],
            "falsifiable_prediction": "Signal propagation satisfies v_g < 1 and v_p * v_g = 1 at all momenta.",
            "sympy_code": (
                "import sympy as sp\n"
                "k, m = sp.symbols('k m', positive=True)\n"
                "omega = sp.sqrt(k**2 + m**2)\n"
                "RESULT_EXPR = sp.diff(omega, k)\n"
                "assert sp.simplify((omega / k) * RESULT_EXPR - 1) == 0\n"
                "assert sp.limit(RESULT_EXPR, k, sp.oo) == 1\n"
            ),
        },
    ),
}


def get_eval_case(case_id: str) -> EvalCase:
    """Return a benchmark case by ID or raise KeyError with valid choices."""
    if case_id not in EVAL_CASES:
        valid = ", ".join(sorted(EVAL_CASES))
        raise KeyError(f"Unknown eval case '{case_id}'. Available cases: {valid}")
    return EVAL_CASES[case_id]


VALID_TIER_FILTERS: tuple[str, ...] = (
    "all",
    "foundational",
    "hard",
    "tier1_quals",
    "tier2_arxiv",
    "tier3_numeric",
)


def list_eval_cases(
    case_ids: list[str] | None = None,
    *,
    tier: str | None = None,
) -> list[EvalCase]:
    """Return requested benchmark cases in order, optionally filtered by `tier`."""
    if case_ids is not None:
        cases = [get_eval_case(cid) for cid in dict.fromkeys(case_ids)]
    else:
        cases = list(EVAL_CASES.values())

    if tier is None or tier == "all":
        return cases
    if tier == "hard":
        return [c for c in cases if c.tier != "foundational"]
    if tier not in VALID_TIER_FILTERS:
        valid = ", ".join(VALID_TIER_FILTERS)
        raise KeyError(f"Unknown tier filter '{tier}'. Available tiers: {valid}")
    return [c for c in cases if c.tier == tier]


from .cases_hard import HARD_EVAL_CASES  # noqa: E402

EVAL_CASES.update(HARD_EVAL_CASES)
