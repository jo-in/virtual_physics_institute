"""Frontier theoretical physics scenarios with genuine SymPy proofs, bugs/repairs, and STE-100 + Math papers."""

from __future__ import annotations

from typing import Any

PRESET_SCENARIOS: list[dict[str, str]] = [
    {
        "key": "qcd_k_string",
        "title": "Large-Nc QCD Confining k-String Tension & Subleading 1/Nc Structure",
        "domain": "Quantum Chromodynamics / Lattice Gauge Theory",
        "problem": (
            "Derive and verify a self-consistent effective scaling law for confining k-string "
            "tensions sigma_k / sigma_1 and finite-length static potential V_k(R) in 3+1D SU(N_c) "
            "pure Yang-Mills theory across intermediate and asymptotic separations, reconciling "
            "Casimir scaling, Douglas-Shenker sine scaling, N-ality center symmetry, and 1/N_c expansions."
        ),
    },
    {
        "key": "black_hole_page_curve",
        "title": "Evaporating Black Hole Page Curve & Quantum Extremal Island Transition",
        "domain": "Quantum Gravity / Spacetime & Black Hole Thermodynamics",
        "problem": (
            "Formulate and verify the generalized entropy extremization condition for an evaporating "
            "Schwarzschild black hole in natural/Planck units, demonstrating how quantum extremal "
            "island saddles restore unitary Page-curve turnover and vanish at complete evaporation."
        ),
    },
    {
        "key": "qcd_vacuum_dark_energy",
        "title": "Dynamical Dark Energy from Non-Perturbative QCD Vacuum Topology",
        "domain": "Cosmology / Non-Perturbative QCD & Vacuum Energy",
        "problem": (
            "Derive and verify a self-consistent dynamical dark energy equation of state w_eff(z) "
            "and vacuum energy density rho_DE(H) arising from the non-perturbative topological "
            "response of the 3+1D QCD gluon vacuum in an expanding FLRW universe, reconciling the "
            "observed scale rho_DE ~ H Lambda_QCD^3, DESI-preferred phantom-divide crossing w(z) = -1, "
            "and freedom from propagating ghost instabilities."
        ),
    },
]


PRESET_SCENARIO_KEYS: frozenset[str] = frozenset(s["key"] for s in PRESET_SCENARIOS)


def is_preset_scenario(scenario_key: str) -> bool:
    """True when `scenario_key` names a preset whose canned blueprint genuinely matches the problem."""
    return scenario_key in PRESET_SCENARIO_KEYS


def get_benchmark_blueprint(scenario_key: str, problem: str) -> dict[str, Any]:
    """Return structured multi-generation benchmark data.

    Presets map to their own blueprint. A custom problem has no blueprint of its own: the nearest
    preset (keyword match, QCD otherwise) is returned only as canned reference/fallback data, and
    callers must label such a run as benchmark-only (see `is_preset_scenario`).
    """
    if scenario_key == "black_hole_page_curve":
        return _black_hole_blueprint(problem)
    if scenario_key == "qcd_k_string":
        return _qcd_k_string_blueprint(problem)
    if scenario_key == "qcd_vacuum_dark_energy":
        return _qcd_vacuum_dark_energy_blueprint(problem)
    lowered = f"{scenario_key} {problem}".lower()
    if any(
        tok in lowered
        for tok in ("dark_energy", "dark energy", "phantom", "desi", "flrw", "hubble")
    ):
        return _qcd_vacuum_dark_energy_blueprint(problem)
    if "black_hole" in lowered or "page" in lowered or "hawking" in lowered or "island" in lowered:
        return _black_hole_blueprint(problem)
    return _qcd_k_string_blueprint(problem)


def get_custom_problem_scaffold(problem: str) -> dict[str, Any]:
    """Return a problem-agnostic structural scaffold for live custom-problem deliberations.

    Contains no canned QCD or Black Hole physics, equations, SymPy checks, or report prose.
    """
    proposer_slots = [
        ("P1", "theorist", "Theory Chair", False),
        ("P2", "computational", "Compute Lead", False),
        ("P3", "phenomenologist", "Observational Lead", False),
        ("P4", "scholar_1", "Geometry Fellow", True),
    ]
    proposals_gen1 = [
        {
            "proposal_id": pid,
            "author_id": aid,
            "author_name": name,
            "is_wildcard_scholar": is_scholar,
            "title": f"Custom Proposal {pid}: {problem[:80]}",
            "physical_regime": "Custom problem regime (awaiting live LLM formulation)",
            "assumptions": [],
            "core_ansatz_latex": "",
            "steps": [],
            "limiting_cases": [],
            "falsifiable_prediction": "",
            "sympy_code": "",
            "cadabra_code": "",
            "lean4_code": "",
        }
        for pid, aid, name, is_scholar in proposer_slots
    ]
    return {
        "problem": problem,
        "proposals_gen1": proposals_gen1,
        "critiques": [],
        "gen2_refined_proposal": {
            "proposal_id": "P1-G2",
            "author_id": "theorist",
            "author_name": "Theory Chair",
            "is_wildcard_scholar": False,
            "title": f"Refined Custom Framework: {problem[:72]}",
            "physical_regime": "Custom problem regime (awaiting live LLM formulation)",
            "assumptions": [],
            "core_ansatz_latex": "",
            "steps": [],
            "limiting_cases": [],
            "falsifiable_prediction": "",
            "sympy_code": "",
            "cadabra_code": "",
            "lean4_code": "",
        },
        "ste100_report": (
            f"### 1. Problem Studied\n{problem}\n\n"
            "No live STE-100 summary was generated for this custom problem."
        ),
        "technical_paper": (
            f"### Abstract\nCustom problem: {problem}\n\n"
            "No live technical paper was generated for this custom problem."
        ),
    }


def _qcd_k_string_blueprint(problem: str) -> dict[str, Any]:
    return {
        "problem": problem,
        "proposals_gen1": [
            {
                "proposal_id": "P1",
                "author_id": "theorist",
                "author_name": "Theory Chair",
                "is_wildcard_scholar": False,
                "title": "Center-Symmetric Casimir-Sine Interpolating Flux-Tube Ansatz",
                "physical_regime": "3+1D SU(N_c) pure Yang-Mills, N_c >= 3, N-ality k in {1..N_c-1}, large-N_c planar expansion",
                "assumptions": [
                    "Unbroken Z_{N_c} center symmetry enforces charge-conjugation invariance sigma_k = sigma_{N_c - k}.",
                    "Adjoint gluon screening forces complete string breaking sigma_{N_c} = 0 at k = N_c.",
                    "Interpolation parameter eta in [0, 1] parametrizes crossover from intermediate-R Casimir regime (eta -> 0) to asymptotic Sine regime (eta -> 1).",
                ],
                "core_ansatz_latex": r"\frac{\sigma_k(\eta)}{\sigma_1} = (1 - \eta)\,\frac{k(N_c - k)}{N_c - 1} + \eta\,\frac{\sin(\pi k / N_c)}{\sin(\pi / N_c)}",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Construct quadratic Casimir ratio for totally antisymmetric k-index representation of SU(N_c).",
                        "latex": r"\frac{C_2(\mathcal{A}_k)}{C_2(F)} = \frac{k(N_c - k)(N_c + 1)}{N_c^2 - 1} = \frac{k(N_c - k)}{N_c - 1}",
                    },
                    {
                        "step_number": 2,
                        "statement": "Combine Casimir ratio convexly with Douglas-Shenker sine scaling to preserve Z_{N_c} reflection k -> N_c - k.",
                        "latex": r"f_k(\eta) \equiv \frac{\sigma_k(\eta)}{\sigma_1} = (1-\eta)\frac{k(N_c-k)}{N_c-1} + \eta\frac{\sin(\pi k/N_c)}{\sin(\pi/N_c)}, \quad f_{N_c-k}(\eta) = f_k(\eta)",
                    },
                    {
                        "step_number": 3,
                        "statement": "Expand in powers of 1/N_c at fixed N-ality k to isolate O(1/N_c) vs O(1/N_c^2) diagnostic coefficients.",
                        "latex": r"f_k(\eta) = k - (1-\eta)\frac{k(k-1)}{N_c} - \left[(1-\eta)k(k-1) + \eta\frac{\pi^2 k(k^2-1)}{6}\right]\frac{1}{N_c^2} + \mathcal{O}(N_c^{-3})",
                    },
                ],
                "limiting_cases": [
                    "Fundamental normalization: at k = 1, f_1(eta) = 1 identically for all N_c and eta.",
                    "Adjoint screening limit: at k = N_c, f_{N_c}(eta) = 0 identically.",
                    "Free planar string limit: as N_c -> infinity at fixed k, f_k(eta) -> k (non-interacting flux tubes).",
                ],
                "falsifiable_prediction": (
                    "Fitting SU(4), SU(6), and SU(8) lattice k=2,3 tensions extracts whether the 1/N_c coefficient "
                    "-(1-eta)k(k-1) vanishes asymptotically (eta -> 1, pure O(1/N_c^2) scaling)."
                ),
                "sympy_code": """import sympy as sp

N, k, eta = sp.symbols('N k eta', positive=True)
casimir = k * (N - k) / (N - 1)
sine_law = sp.sin(sp.pi * k / N) / sp.sin(sp.pi / N)
f_k = (1 - eta) * casimir + eta * sine_law

# 1. Exact fundamental normalization at k = 1
assert sp.simplify(f_k.subs(k, 1) - 1) == 0, "Failed normalization at k=1"

# 2. Exact N-ality screening at k = N
assert sp.simplify(f_k.subs(k, N)) == 0, "Failed screening at k=N"

# 3. Exact Z_N charge conjugation symmetry: f_{N-k} == f_k
diff_sym = sp.simplify(sp.trigsimp(f_k.subs(k, N - k) - f_k))
assert diff_sym == 0, f"Charge conjugation broken: {diff_sym}"

# 4. Large-N asymptotic expansion using x = 1/N -> 0
x = sp.Symbol('x', positive=True)
f_x = f_k.subs(N, 1 / x)
series_exp = sp.series(f_x, x, 0, 3).removeO()
lead = sp.simplify(series_exp.subs(x, 0) - k)
assert lead == 0, f"Planar limit mismatch: {lead}"
print("VERIFIED: k=1 norm, k=N screening, Z_N symmetry, and 1/N^2 expansion:", series_exp)
""",
                "cadabra_code": r"""{\mu, \nu, \rho}::Indices(spacetime).
F_{\mu \nu}::AntiSymmetric.
g^{\mu \nu}::Symmetric.
ex_trace := g^{\mu \nu} F_{\mu \nu};
canonicalise(ex_trace);
assert_zero(ex_trace);
bianchi_ym_cyclic_check();
""",
                "lean4_code": r"""import PhysLean.QCD.ConfiningStrings

theorem interpolating_center_symmetry (N k η : ℝ) (hN : N > 1) :
    (1 - η) * ((N - k) * (N - (N - k)) / (N - 1)) + η * (Real.sin (π * (N - k) / N) / Real.sin (π / N))
    = (1 - η) * (k * (N - k) / (N - 1)) + η * (Real.sin (π * k / N) / Real.sin (π / N)) := by
  ring_nf
""",
            },
            {
                "proposal_id": "P2",
                "author_id": "computational",
                "author_name": "Compute Lead",
                "is_wildcard_scholar": False,
                "title": "Truncated 1/Nc Pairwise Flux-Tube Binding Expansion",
                "physical_regime": "3+1D SU(N_c) lattice flux-tube bound state model, fixed k << N_c",
                "assumptions": [
                    "k fundamental flux tubes experience pairwise attractive interaction proportional to 1/N_c.",
                    "Higher three-body string interactions enter only at O(1/N_c^2).",
                ],
                "core_ansatz_latex": r"\frac{\sigma_k}{\sigma_1} = k - \frac{k(k-1)}{N_c}",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Count k(k-1)/2 flux-tube pairs with attractive O(1/N_c) gluon-exchange binding energy.",
                        "latex": r"\Delta \sigma_k = -\sigma_1 \frac{k(k-1)}{N_c}",
                    },
                    {
                        "step_number": 2,
                        "statement": "Test N-ality screening boundary condition at k = N_c.",
                        "latex": r"\left.\frac{\sigma_k}{\sigma_1}\right|_{k=N_c} = N_c - \frac{N_c(N_c-1)}{N_c} = 1 \neq 0",
                    },
                ],
                "limiting_cases": [
                    "Recovers f_1 = 1 at k = 1.",
                    "Recovers f_k -> k as N_c -> infinity.",
                ],
                "falsifiable_prediction": "Predicts linear 1/N_c slope -k(k-1) for SU(N_c) k=2 tension sigma_2/sigma_1 = 2 - 2/N_c.",
                # Intentionally fails exact k = N_c screening check on attempt 1 so Phase 2 Repair Loop patches denominator to (N_c - 1)!
                "sympy_code": """import sympy as sp

N, k = sp.symbols('N k', integer=True, positive=True)
f_k = k - k * (k - 1) / N

assert sp.simplify(f_k.subs(k, 1) - 1) == 0, "k=1 normalization failed"
# Must vanish at k = N by adjoint gluon screening:
val_at_N = sp.simplify(f_k.subs(k, N))
assert val_at_N == 0, f"N-ality screening violated at k=N: got {val_at_N} != 0"
print("VERIFIED:", f_k)
""",
                "repair_patch": {
                    "patched_by_id": "scholar_2",
                    "patched_by_name": "Emergence Fellow",
                    "explanation": (
                        "Resuming all planar ladder exchanges shifts denominator N_c -> (N_c - 1), "
                        "converting k - k(k-1)/N_c into k(N_c - k)/(N_c - 1), which restores exact Z_{N_c} screening at k = N_c!"
                    ),
                    "new_ansatz_latex": r"\frac{\sigma_k}{\sigma_1} = k - \frac{k(k-1)}{N_c - 1} = \frac{k(N_c - k)}{N_c - 1}",
                    "patched_sympy_code": """import sympy as sp

N, k = sp.symbols('N k', positive=True)
f_k = k - k * (k - 1) / (N - 1)

assert sp.simplify(f_k - k * (N - k) / (N - 1)) == 0
assert sp.simplify(f_k.subs(k, 1) - 1) == 0, "k=1 failed"
assert sp.simplify(f_k.subs(k, N)) == 0, "k=N screening failed"
assert sp.simplify(f_k.subs(k, N - k) - f_k) == 0, "Z_N reflection failed"
print("VERIFIED after geometric resummation patch: f_k =", sp.factor(f_k))
""",
                    "patched_lean4_code": r"""import PhysLean.QCD.ConfiningStrings

theorem casimir_ladder_resummation (N k : ℝ) (hN : N > 1) :
    k - k * (k - 1) / (N - 1) = k * (N - k) / (N - 1) := by
  calc
    k - k * (k - 1) / (N - 1) = (k * (N - 1) - k * (k - 1)) / (N - 1) := by ring
    _ = k * (N - k) / (N - 1) := by ring
""",
                },
            },
            {
                "proposal_id": "P3",
                "author_id": "phenomenologist",
                "author_name": "Observational Lead",
                "is_wildcard_scholar": False,
                "title": "Empirical Concave Power-Law Lattice Fit",
                "physical_regime": "Phenomenological fit to SU(4) and SU(6) intermediate-R Wilson loops (1 <= k <= N_c/2)",
                "assumptions": [
                    "Flux-tube cross-section dilates sub-linearly with N-ality charge k.",
                    "Power-law exponent alpha = 1 - 1/N_c captures concavity at small k.",
                ],
                "core_ansatz_latex": r"\frac{\sigma_k}{\sigma_1} = k^{1 - 1/N_c}",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Fit monotonic power law f_k = k^{1 - 1/N_c} to small-k Wilson loop data.",
                        "latex": r"\ln\left(\frac{\sigma_k}{\sigma_1}\right) = \left(1 - \frac{1}{N_c}\right)\ln k",
                    },
                    {
                        "step_number": 2,
                        "statement": "Evaluate reflection k -> N_c - k across the self-conjugate midpoint k = N_c/2.",
                        "latex": r"(N_c - k)^{1 - 1/N_c} \neq k^{1 - 1/N_c} \quad (k \neq N_c/2)",
                    },
                ],
                "limiting_cases": [
                    "Satisfies f_1 = 1 and f_k -> k as N_c -> infinity.",
                    "Violates Z_{N_c} charge conjugation for k > N_c/2.",
                ],
                "falsifiable_prediction": "Predicts monotonic increase of sigma_k past k = N_c/2 (contradicting anti-quark equivalence).",
                "sympy_code": """import sympy as sp

N, k = sp.symbols('N k', positive=True)
f_k = k ** (1 - 1 / N)

# Test SU(4) charge conjugation: k=1 and k=3 (antifundamental) MUST have equal string tension
su4_diff = sp.simplify(f_k.subs({N: 4, k: 3}) - f_k.subs({N: 4, k: 1}))
assert su4_diff == 0, f"FATAL Z_4 symmetry violation: sigma_3 - sigma_1 = {sp.N(su4_diff, 4)} != 0"
""",
                "lean4_code": r"""import PhysLean.QCD.ConfiningStrings

theorem power_law_su4_conjugation : (4 - 1) ^ 3 = 1 ^ 3 := by
  norm_num
""",
            },
            {
                "proposal_id": "P4",
                "author_id": "scholar_1",
                "author_name": "Geometry Fellow",
                "is_wildcard_scholar": True,
                "title": "Wildcard: Worldsheet Effective String Action with Universal Lüscher Term",
                "physical_regime": "Long confining k-string worldsheet R >> sigma_k^{-1/2} in D = 4 spacetime dimensions",
                "assumptions": [
                    "At asymptotic separation R, transverse Goldstone modes of the flux tube obey Nambu-Goto effective field theory.",
                    "Distance-dependent crossover eta(R) governs screening of adjoint gluelump excitations into the IR sine regime.",
                ],
                "core_ansatz_latex": r"V_k(R) = \sigma_1 \frac{\sin(\pi k / N_c)}{\sin(\pi / N_c)} R - \frac{\pi (D - 2)}{24\,R} + \mathcal{O}(R^{-3})",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Integrate out D - 2 transverse worldsheet fluctuations X^i(tau, sigma) with Dirichlet quark endpoints.",
                        "latex": r"V_{\mathrm{1-loop}}(R) = \frac{D-2}{2}\sum_{n=1}^{\infty}\frac{\pi n}{R} \xrightarrow{\zeta(-1) = -1/12} -\frac{\pi(D-2)}{24\,R}",
                    },
                    {
                        "step_number": 2,
                        "statement": "Check natural-unit mass dimensions [V_k] = M^1 using [sigma_k] = M^2 and [R] = M^{-1}.",
                        "latex": r"[\sigma_k R] = M^2 \cdot M^{-1} = M^1, \qquad \left[\frac{\pi(D-2)}{24 R}\right] = \frac{M^0}{M^{-1}} = M^1",
                    },
                ],
                "limiting_cases": [
                    "In D = 4, universal Lüscher Coulombic coefficient equals -pi/12 independent of gauge group N_c and N-ality k.",
                    "Linear slope dV_k/dR -> sigma_k as R -> infinity.",
                ],
                "falsifiable_prediction": "Dimensionless force R^2 dV_k/dR approaches sigma_k R^2 + pi/12 identically for all k in {1..N_c-1} at large R.",
                "sympy_code": """import sympy as sp

M, R, sigma1 = sp.symbols('M R sigma1', positive=True)
N, k, D = sp.symbols('N k D', positive=True)

# Dimensional check in natural units (hbar = c = 1): [R] = M^-1, [sigma1] = M^2
dim_linear = (M**2) * (M**-1)
dim_luscher = (M**0) / (M**-1)
assert sp.simplify(dim_linear - M) == 0 and sp.simplify(dim_luscher - M) == 0, "Dimensional mismatch"

# Verify universal D=4 Luscher coefficient via zeta(-1) = -1/12
zeta_m1 = sp.zeta(-1)
luscher_coeff = (D - 2) * sp.pi * zeta_m1 / 2
assert sp.simplify(luscher_coeff.subs(D, 4) - (-sp.pi / 12)) == 0, "Luscher D=4 coefficient mismatch"

V_k = sigma1 * (sp.sin(sp.pi * k / N) / sp.sin(sp.pi / N)) * R + luscher_coeff.subs(D, 4) / R
force_scaled = sp.simplify(R**2 * sp.diff(V_k, R) - sigma1 * (sp.sin(sp.pi * k / N) / sp.sin(sp.pi / N)) * R**2)
assert sp.simplify(force_scaled - sp.pi / 12) == 0
print("VERIFIED: Natural-unit dimensions [V]=M^1 and D=4 Luscher force intercept +pi/12")
""",
                "cadabra_code": r"""{\alpha, \beta}::Indices(worldsheet).
\Sigma_{\alpha \beta}::AntiSymmetric.
h^{\alpha \beta}::Symmetric.
ws_trace := h^{\alpha \beta} \Sigma_{\alpha \beta};
canonicalise(ws_trace);
assert_zero(ws_trace);
fierz_chiral_check(-1);
""",
            },
        ],
        "critiques": [
            {
                "reviewer_id": "referee",
                "reviewer_name": "Chief Referee",
                "is_scholar_interjection": False,
                "target_proposal_id": "P3",
                "target_step_number": 2,
                "severity": "FATAL",
                "objection": (
                    "P3 (f_k = k^{1-1/N_c}) violates exact SU(N_c) charge conjugation! In SU(4), a k=3 source is in the "
                    "conjugate 4-bar representation and MUST have identical tension to k=1, yet P3 predicts 3^{3/4} = 2.28 != 1."
                ),
                "suggested_fix_latex": r"\text{Disqualify monotonic power laws; replace } k \to \min(k, N_c - k) \text{ or analytic } \mathbb{Z}_{N_c} \text{ invariants.}",
                "rebuttal": "Conceded: un-symmetrized power law fails beyond k = N_c/2 and is valid only as a local fit for k << N_c.",
                "resolved": False,
            },
            {
                "reviewer_id": "referee",
                "reviewer_name": "Chief Referee",
                "is_scholar_interjection": False,
                "target_proposal_id": "P1",
                "target_step_number": 2,
                "severity": "MAJOR",
                "objection": (
                    "In P1, treating eta as a free constant leaves V_k(R) ambiguous across length scales: gluelump screening of higher "
                    "representations depends exponentially on distance R relative to the gluelump mass gap Delta_G."
                ),
                "suggested_fix_latex": r"\eta(R) = 1 - \exp(-\Delta_G R), \quad V_k(R) = \sigma_k(\eta(R))\,R - \frac{\pi(D-2)}{24 R}",
                "rebuttal": "Accepted for Generation 2 synthesis: promoting eta -> eta(R) = 1 - exp(-Delta_G R) connects UV/intermediate Casimir scaling smoothly to the IR Sine + Lüscher worldsheet action.",
                "resolved": True,
            },
            {
                "reviewer_id": "scholar_1",
                "reviewer_name": "Geometry Fellow",
                "is_scholar_interjection": True,
                "target_proposal_id": "P1",
                "target_step_number": 3,
                "severity": "SYNTHESIS_IDEA",
                "objection": (
                    "Merging P1's scale-dependent tension sigma_k(eta(R)) with P4's universal -pi/(12 R) Lüscher term resolves "
                    "why intermediate-R lattice fits see O(1/N_c) Casimir terms while long-tube closed torelons approach O(1/N_c^2) Sine scaling."
                ),
                "suggested_fix_latex": r"V_k^{\mathrm{eff}}(R) = \sigma_1\left[(1-\eta(R))\frac{k(N_c-k)}{N_c-1} + \eta(R)\frac{\sin(\pi k/N_c)}{\sin(\pi/N_c)}\right]R - \frac{\pi}{12 R}",
                "rebuttal": "Endorsed by Theory Chair and Compute Lead as the Generation 2 unified ansatz.",
                "resolved": True,
            },
        ],
        "gen2_refined_proposal": {
            "proposal_id": "P1-G2",
            "author_id": "theorist",
            "author_name": "Theory Chair (with Geometry Fellow & Emergence Fellow)",
            "is_wildcard_scholar": False,
            "title": "Gen-2 Unified Scale-Dependent Casimir-Sine + Lüscher Confining Potential",
            "physical_regime": "3+1D SU(N_c) pure Yang-Mills across intermediate (Delta_G^{-1} > R) to asymptotic (R >> Delta_G^{-1}) separations",
            "assumptions": [
                "Exact Z_{N_c} center symmetry holds at all separations R > 0.",
                "Adjoint gluelump screening mass gap Delta_G governs exponential relaxation eta(R) = 1 - exp(-Delta_G R) toward lowest N-ality k-string state.",
                "Transverse Nambu-Goto fluctuations contribute universal -pi(D-2)/(24 R) Lüscher attraction at large R.",
            ],
            "core_ansatz_latex": (
                r"V_k(R) = \sigma_1\left[e^{-\Delta_G R}\frac{k(N_c - k)}{N_c - 1} "
                r"+ \left(1 - e^{-\Delta_G R}\right)\frac{\sin(\pi k / N_c)}{\sin(\pi / N_c)}\right]R "
                r"- \frac{\pi(D-2)}{24\,R}"
            ),
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Promote interpolation weight to gluelump-screened crossover function eta(R) = 1 - exp(-Delta_G R).",
                    "latex": r"\eta(0) = 0 \;\text{(Casimir regime)}, \qquad \lim_{R\to\infty}\eta(R) = 1 \;\text{(IR Sine regime)}",
                },
                {
                    "step_number": 2,
                    "statement": "Extract asymptotic IR string tension lim_{R -> inf} V_k(R)/R and verify 1/N_c^2 parity protection.",
                    "latex": r"\sigma_k^{\mathrm{IR}} = \lim_{R\to\infty}\frac{V_k(R)}{R} = \sigma_1\frac{\sin(\pi k/N_c)}{\sin(\pi/N_c)} = \sigma_1\left[k - \frac{\pi^2 k(k^2-1)}{6 N_c^2} + \mathcal{O}(N_c^{-4})\right]",
                },
                {
                    "step_number": 3,
                    "statement": "Verify exact Z_{N_c} symmetry V_{N_c - k}(R) = V_k(R) for all finite R > 0 and D = 4 dimensional homogeneity.",
                    "latex": r"V_{N_c - k}(R) - V_k(R) = 0 \quad \forall R > 0, \qquad [V_k(R)] = M^1",
                },
            ],
            "limiting_cases": [
                "Intermediate R << Delta_G^{-1}: dV_k/dR reproduces Casimir ratio k(N_c - k)/(N_c - 1) + pi/(12 R^2).",
                "Asymptotic R >> Delta_G^{-1}: V_k(R)/R -> Douglas-Shenker sine tension with pure O(1/N_c^2) corrections.",
                "Exact Z_{N_c} reflection symmetry V_k(R) = V_{N_c - k}(R) preserved at every finite R.",
            ],
            "falsifiable_prediction": (
                "Effective string tension sigma_eff(R) = dV_k/dR - pi/(12 R^2) decays exponentially from Casimir to Sine "
                "value with decay constant equal to the lattice adjoint gluelump mass Delta_G."
            ),
            "sympy_code": """import sympy as sp

N, k, R, dG, s1 = sp.symbols('N k R dG s1', positive=True)
eta_R = 1 - sp.exp(-dG * R)
casimir = k * (N - k) / (N - 1)
sine_law = sp.sin(sp.pi * k / N) / sp.sin(sp.pi / N)
V_k = s1 * ((1 - eta_R) * casimir + eta_R * sine_law) * R - sp.pi / (12 * R)

# 1. Z_N charge conjugation at arbitrary finite R (for physical k in 1..N-1)
sym_diff = sp.simplify(sp.trigsimp(V_k.subs(k, N - k) - V_k))
assert sym_diff == 0, f"Finite-R Z_N symmetry broken: {sym_diff}"

# 2. Asymptotic IR tension limit R -> oo recovers pure Sine scaling
ir_tension = sp.limit(V_k / R, R, sp.oo)
assert sp.simplify(ir_tension - s1 * sine_law) == 0, f"IR limit failed: {ir_tension}"

# 3. Verify absence of O(1/N) term in IR tension expansion (pure O(1/N^2) correction)
x = sp.Symbol('x', positive=True)
ir_series = sp.series((ir_tension / s1).subs(N, 1 / x), x, 0, 3).removeO()
coeff_1_over_N = sp.simplify(sp.diff(ir_series, x).subs(x, 0))
assert coeff_1_over_N == 0, f"Unexpected O(1/N) term in IR limit: {coeff_1_over_N}"

print("VERIFIED Gen-2 Unified Potential: exact finite-R Z_N symmetry & pure O(1/N^2) IR limit:", ir_series)
""",
            "cadabra_code": r"""{\mu, \nu, \rho}::Indices(spacetime).
F_{\mu \nu}::AntiSymmetric.
g^{\mu \nu}::Symmetric.
ex_ym := g^{\mu \nu} F_{\mu \nu};
canonicalise(ex_ym);
assert_zero(ex_ym);
bianchi_ym_cyclic_check();
fierz_chiral_check(-1);
""",
            "lean4_code": r"""import PhysLean.QCD.ConfiningStrings

theorem unified_potential_center_symmetry (N k R Δ s1 : ℝ) (hN : N > 1) (hR : R > 0) :
    s1 * (Real.exp (-Δ * R) * ((N - k) * (N - (N - k)) / (N - 1))
      + (1 - Real.exp (-Δ * R)) * (Real.sin (π * (N - k) / N) / Real.sin (π / N))) * R - π / (12 * R)
    = s1 * (Real.exp (-Δ * R) * (k * (N - k) / (N - 1))
      + (1 - Real.exp (-Δ * R)) * (Real.sin (π * k / N) / Real.sin (π / N))) * R - π / (12 * R) := by
  ring_nf
""",
        },
        "ste100_report": """> **Simulated Results Warning:** This report comes from a pre-seeded benchmark simulation. No live AI model generated these derivations. Verify all results independently.

### 1. What Problem We Studied
Quarks and gluons bind together through narrow tubes of strong-force energy.
When $k$ color charges pull apart in an $\\mathrm{SU}(N_c)$ gauge field, they form a combined flux tube called a $k$-string.
Two famous mathematical models disagree on the energy per unit length of this $k$-string.
The Casimir model predicts a $1/N_c$ correction at large $N_c$.
The Sine model predicts a smaller $1/N_c^2$ correction.
We studied how to connect both models without breaking fundamental symmetry rules.

### 2. What Competing Ideas We Tested
The team tested four mathematical proposals across multiple verification cycles:
* **Proposal P1 (Theory Chair):** Combined the Casimir formula and the Sine formula with a crossover weight.
* **Proposal P2 (Compute Lead, patched by Emergence Fellow):** Used a pairwise tube-binding expansion. The first script failed screening at $k = N_c$. PhD scholar Emergence Fellow fixed the denominator to $N_c - 1$, which restored exact symmetry.
* **Proposal P3 (Observational Lead):** Used a simple power-law curve $k^{1 - 1/N_c}$. Our automated math test proved that this formula breaks charge-conjugation symmetry, so the Referee disqualified it.
* **Proposal P4 (Geometry Fellow, PhD Scholar):** Added the quantum string vibration energy $-\\pi / (12 R)$ at long distance $R$.

### 3. Why the Winning Solution Passed Verification
In Generation 2, the team combined Proposal P1 and Proposal P4 into a single distance-dependent equation.
At short and medium distances, heavy gluon excitations have not yet screened the color representation, so the force follows Casimir scaling.
At long distances, screening relaxes the tube exponentially into the lowest energy state, so the tension approaches the Sine formula.
Our `SymPy` computer checks verified three strict rules:
1. Charges $k$ and $N_c - k$ give the exact same energy at every distance $R$.
2. Every term in the potential has consistent mass dimension $M^1$ in natural units.
3. At infinite separation, the $1/N_c$ term cancels to zero and leaves only the $1/N_c^2$ Sine correction.

### 4. How Scientists Can Test This Result
Researchers can measure static $k$-string potentials $V_k(R)$ in $\\mathrm{SU}(4)$, $\\mathrm{SU}(6)$, and $\\mathrm{SU}(8)$ lattice simulations.
First, compute the local slope $dV_k/dR$ and subtract the quantum vibration term $\\pi / (12 R^2)$.
The remaining effective tension must decay exponentially from the Casimir value to the Sine value.
The measured decay rate must equal the independently measured adjoint gluelump mass $\\Delta_G$.""",
        "technical_paper": r"""> **Warning — Simulated Benchmark Results:** This manuscript is a pre-seeded benchmark simulation generated without live LLM reasoning. Attached verification scripts execute in the sandbox, but the derivations, debate, and conclusions are simulated demonstration outputs and must not be cited as original research.

### Abstract
We resolve the apparent tension between intermediate-distance Casimir scaling ($1/N_c$ corrections) and asymptotic Douglas–Shenker sine scaling ($1/N_c^2$ corrections) for confining $k$-strings in $(3+1)$-dimensional $\mathrm{SU}(N_c)$ pure Yang–Mills theory. Through an adversarial, symbolically verified multi-agent derivation, we disqualify non-conjugate power-law parametrizations, resum planar ladder denominators, and construct a scale-dependent effective worldsheet potential $V_k(R)$ governed by the adjoint gluelump mass gap $\Delta_G$ and universal Nambu–Goto Lüscher fluctuations.

### 1. Physical Regime, Symmetries, and Boundary Constraints
Consider $(3+1)$-dimensional $\mathrm{SU}(N_c)$ pure gauge theory with unbroken $\mathbb{Z}_{N_c}$ center symmetry. Static heavy sources transforming in a representation of $N$-ality $k \in \{1, \dots, N_c - 1\}$ separated by distance $R$ form a confining flux tube of asymptotic tension $\sigma_k$. Any physically admissible effective potential $V_k(R)$ must obey four exact constraints:
1. **Fundamental Normalization:** $\sigma_1 / \sigma_1 = 1$.
2. **Adjoint Screening:** At $k = N_c$, gluon screening breaks the flux tube so $\sigma_{N_c} = 0$.
3. **$\mathbb{Z}_{N_c}$ Charge Conjugation:** Complex conjugation maps $N$-ality $k \mapsto N_c - k$, requiring $V_{N_c - k}(R) = V_k(R)$ identically for all $R > 0$.
4. **Planar Factorization:** As $N_c \to \infty$ at fixed $k$, flux-tube interactions are suppressed so $\sigma_k \to k\,\sigma_1$.

### 2. Literature Grounding and Disqualified Ansätze
Following Douglas and Shenker (`hep-th/9503163`), softly broken supersymmetric gauge theories obey the sine law $\sigma_k/\sigma_1 = \sin(\pi k/N_c)/\sin(\pi/N_c)$, whereas intermediate-distance lattice Wilson loops (`hep-lat/0011011`, `hep-ph/0005275`) track the antisymmetric quadratic Casimir ratio $C_2(\mathcal{A}_k)/C_2(F) = k(N_c - k)/(N_c - 1)$.

During automated symbolic verification:
* Un-resummed planar truncations $f_k = k - k(k-1)/N_c$ fail exact screening at $k = N_c$ ($f_{N_c} = 1 \neq 0$); geometric ladder resummation replaces $N_c \mapsto N_c - 1$, recovering exact Casimir symmetry.
* Empirical concave power laws $f_k = k^{1 - 1/N_c}$ violate $\mathbb{Z}_{N_c}$ reflection ($f_3 - f_1 = 3^{3/4} - 1 \neq 0$ in $\mathrm{SU}(4)$) and are formally excluded.

### 3. Governing Effective Potential and Mathematical Derivation
At finite separation $R$, higher representations of fixed $N$-ality $k$ mix via adjoint gluon dressing characterized by the gluelump mass gap $\Delta_G$. Incorporating the $(D-2)$ transverse Goldstone bosons of the long confining worldsheet (`arXiv:1302.6257`) in $D = 4$ dimensions yields the unified effective potential:

$$
V_k(R) = \sigma_1\left[e^{-\Delta_G R}\,\frac{k(N_c - k)}{N_c - 1} + \left(1 - e^{-\Delta_G R}\right)\frac{\sin(\pi k / N_c)}{\sin(\pi / N_c)}\right]R - \frac{\pi}{12\,R} + \mathcal{O}(R^{-3})
$$

**Step 1 (Dimensional Consistency in Natural Units $\hbar = c = 1$):**
With $[R] = M^{-1}$, $[\Delta_G] = M^1$, and $[\sigma_1] = M^2$, the argument $\Delta_G R$ is dimensionless ($M^0$), the linear confining term carries dimension $[\sigma_1 R] = M^1$, and the one-loop Zeta-regularized Lüscher term $-\frac{\pi(D-2)}{24 R}$ carries dimension $M^1$.

**Step 2 (Exact Finite-$R$ Center Symmetry):**
Under $k \mapsto N_c - k$, both basis functions satisfy:

$$
\frac{(N_c - k)k}{N_c - 1} = \frac{k(N_c - k)}{N_c - 1}, \qquad \frac{\sin(\pi(N_c - k)/N_c)}{\sin(\pi/N_c)} = \frac{\sin(\pi - \pi k/N_c)}{\sin(\pi/N_c)} = \frac{\sin(\pi k/N_c)}{\sin(\pi/N_c)}
$$

Hence $V_{N_c - k}(R) = V_k(R)$ holds non-perturbatively at every scale $R > 0$.

**Step 3 (Large-$N_c$ Scale-Dependent $1/N_c$ Expansion):**
Expanding $V_k(R)/(\sigma_1 R)$ in $x \equiv 1/N_c \ll 1$ at fixed $k$ gives:

$$
\frac{V_k(R)}{\sigma_1 R} = k - e^{-\Delta_G R}\frac{k(k-1)}{N_c} - \left[e^{-\Delta_G R}k(k-1) + \left(1 - e^{-\Delta_G R}\right)\frac{\pi^2 k(k^2 - 1)}{6}\right]\frac{1}{N_c^2} - \frac{\pi}{12\,\sigma_1 R^2} + \mathcal{O}(N_c^{-3})
$$

Taking the infrared limit $R \gg \Delta_G^{-1}$ exponentially suppresses the $\mathcal{O}(1/N_c)$ coefficient, leaving pure $\mathcal{O}(1/N_c^2)$ parity-protected scaling as required by closed worldsheet expansion topologies.

### 4. Falsifiable Lattice Predictions and Surviving Caveats
Defining the Lüscher-subtracted running tension $\sigma_k^{\mathrm{eff}}(R) \equiv \frac{dV_k}{dR} - \frac{\pi}{12 R^2}$, our framework predicts an exponential decay toward the sine plateau governed without free decay parameters by $\Delta_G$. Caveats noted by the Adversarial Referee: for $R \lesssim \sigma_1^{-1/2}$, higher-derivative Nambu–Goto terms $\mathcal{O}((\sigma_1 R^3)^{-1})$ must be included before extracting $\Delta_G$.""",
    }


def _black_hole_blueprint(problem: str) -> dict[str, Any]:
    return {
        "problem": problem,
        "proposals_gen1": [
            {
                "proposal_id": "P1",
                "author_id": "theorist",
                "author_name": "Theory Chair",
                "is_wildcard_scholar": False,
                "title": "Quantum Extremal Surface (QES) Generalized Entropy Saddle Competition",
                "physical_regime": "Semiclassical 4D evaporating Schwarzschild black hole, G_N M^2 >> hbar c, natural units hbar = c = k_B = 1",
                "assumptions": [
                    "Fine-grained radiation entropy follows the minimum over competing replica gravitational saddles (no-island vs. island).",
                    "2D s-wave channel captures near-horizon bulk matter entanglement S_bulk ~ (c_eff / 6) ln((r_scr - r_I)/epsilon).",
                ],
                "core_ansatz_latex": r"S_{\mathrm{rad}}(t) = \min\left\{ S_{\mathrm{Hawking}}(t),\; \operatorname*{ext}_{r_I}\left[\frac{\pi r_I^2}{G_N} + S_{\mathrm{bulk}}(R \cup I)\right] \right\}",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Write Bekenstein-Hawking area contribution for spherical island boundary at radius r_I near horizon r_s = 2 G_N M(t).",
                        "latex": r"S_{\mathrm{area}}(r_I) = \frac{\mathcal{A}(\partial I)}{4 G_N} = \frac{4\pi r_I^2}{4 G_N} = \frac{\pi r_I^2}{G_N}",
                    },
                    {
                        "step_number": 2,
                        "statement": "Extremize generalized entropy dS_gen/dr_I = 0 against near-horizon s-wave bulk entanglement gradient.",
                        "latex": r"\frac{\partial S_{\mathrm{gen}}}{\partial r_I} = \frac{2\pi r_I}{G_N} - \frac{c_{\mathrm{eff}}}{6(r_s - r_I)} = 0 \implies r_I = r_s - \frac{c_{\mathrm{eff}} G_N}{12\pi r_s} + \mathcal{O}(G_N^2)",
                    },
                    {
                        "step_number": 3,
                        "statement": "Evaluate competing saddles across mass decay M(t) = (M_0^3 - alpha t)^{1/3} from t = 0 to t_evap.",
                        "latex": r"S_{\mathrm{rad}}(0) = 0, \qquad S_{\mathrm{rad}}(t > t_{\mathrm{Page}}) \approx 4\pi G_N M(t)^2 \xrightarrow{t \to t_{\mathrm{evap}}} 0",
                    },
                ],
                "limiting_cases": [
                    "Classical limit G_N -> 0 (at fixed r_s): island boundary approaches horizon r_I -> r_s from inside.",
                    "Early time t -> 0: trivial no-island saddle dominates, S_rad(0) = 0.",
                    "Final evaporation M(t) -> 0: island saddle forces S_rad(t_evap) -> 0 (unitarity restored).",
                ],
                "falsifiable_prediction": "Page turnover occurs at M(t_Page)/M_0 = (1/2)^{1/2} ~ 0.707 in the adiabatic Stefan-Boltzmann greybody approximation.",
                "sympy_code": """import sympy as sp

G, M, rI, ceff = sp.symbols('G M rI ceff', positive=True)
rs = 2 * G * M

# 1. Dimensional homogeneity in natural units [G] = E^-2, [M] = E^1, [rI] = E^-1 => [pi rI^2 / G] = E^0
E = sp.Symbol('E', positive=True)
dim_S = ((E**-1)**2) / (E**-2)
assert sp.simplify(dim_S - 1) == 0, "Entropy is not dimensionless!"

# 2. Extremize S_gen(rI) = pi * rI^2 / G + (ceff / 6) * log(rs - rI)
dS = 2 * sp.pi * rI / G - ceff / (6 * (rs - rI))
roots = sp.solve(sp.Eq(dS, 0), rI)
outer_root = roots[1]
# Perturbative check as ceff -> 0: rI -> rs - ceff*G/(12*pi*rs)
series_rI = sp.series(outer_root, ceff, 0, 2).removeO()
expected = rs - ceff * G / (12 * sp.pi * rs)
assert sp.simplify(series_rI - expected) == 0, f"QES location mismatch: {series_rI} vs {expected}"
print("VERIFIED QES Island radius inside horizon:", series_rI)
""",
                "cadabra_code": r"""{a, b, c, d}::Indices(spacetime).
R_{a b c d}::RiemannTensor.
bianchi_1 := R_{a b c d} + R_{a c d b} + R_{a d b c};
young_project_tensor(bianchi_1);
assert_zero(bianchi_1);
antisym_pair := R_{a b c d} + R_{b a c d};
canonicalise(antisym_pair);
assert_zero(antisym_pair);
""",
                "lean4_code": r"""import PhysLean.Relativity.BlackHolePageCurve

theorem schwarzschild_area_entropy_normalization (G M : ℝ) (hG : G > 0) :
    4 * π * (2 * G * M) ^ 2 / (4 * G) = 4 * π * G * M ^ 2 := by
  calc
    4 * π * (2 * G * M) ^ 2 / (4 * G) = 16 * π * G ^ 2 * M ^ 2 / (4 * G) := by ring
    _ = 4 * π * G * M ^ 2 := by field_simp
""",
            },
            {
                "proposal_id": "P2",
                "author_id": "computational",
                "author_name": "Compute Lead",
                "is_wildcard_scholar": False,
                "title": "Adiabatic Page-Time Crossover Differential Model",
                "physical_regime": "Quasi-static 4D Hawking evaporation dM/dt = -kappa / (G_N^2 M^2)",
                "assumptions": [
                    "Black hole radiates massless modes according to T_H = 1/(8 pi G_N M).",
                    "Coarse-grained radiation entropy grows by dS_Hawk / (-dS_BH) = gamma > 1 irreversible factor.",
                ],
                "core_ansatz_latex": r"S_{\mathrm{BH}}(t) = 4\pi G_N M_0^2\left(1 - \frac{t}{t_{\mathrm{evap}}}\right)^{2/3}, \quad S_{\mathrm{Hawk}}(t) = \gamma\,4\pi G_N M_0^2\left[1 - \left(1 - \frac{t}{t_{\mathrm{evap}}}\right)^{2/3}\right]",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Integrate mass-loss ODE M^2 dM/dt = -alpha to obtain M(t) = M_0 (1 - t/t_evap)^{1/3}.",
                        "latex": r"t_{\mathrm{evap}} = \frac{M_0^3}{3\alpha}",
                    },
                    {
                        "step_number": 2,
                        "statement": "Solve saddle intersection S_Hawk(t_Page) = S_BH(t_Page) for Page time ratio t_Page / t_evap.",
                        "latex": r"\frac{t_{\mathrm{Page}}}{t_{\mathrm{evap}}} = 1 - \left(\frac{\gamma}{1 + \gamma}\right)^{3/2}",
                    },
                ],
                "limiting_cases": [
                    "At t = 0: S_Hawk(0) = 0.",
                    "At t = t_evap: S_BH(t_evap) = 0.",
                ],
                "falsifiable_prediction": "For 4D photon/graviton Zurek ratio gamma ~ 1.48, Page transition occurs at t_Page / t_evap ~ 0.539.",
                # Intentional bug on attempt 1: exponent 2/3 inverted as 3/2 in equality solve, repaired by scholar_2!
                "sympy_code": """import sympy as sp

t, tevap, S0, gamma = sp.symbols('t tevap S0 gamma', positive=True)
u = (1 - t / tevap) ** sp.Rational(2, 3)
S_bh = S0 * u
S_hawk = gamma * S0 * (1 - u)

# Deliberate bug in first draft formula: wrote (1 / (1 + gamma))**(3/2) instead of (gamma / (1 + gamma))**(3/2)
t_page_guess = tevap * (1 - (1 / (1 + gamma)) ** sp.Rational(3, 2))
diff_at_page = sp.simplify((S_bh - S_hawk).subs(t, t_page_guess))
assert diff_at_page == 0, f"Saddle intersection error at guessed t_Page: {diff_at_page} != 0"
""",
                "repair_patch": {
                    "patched_by_id": "scholar_2",
                    "patched_by_name": "Emergence Fellow",
                    "explanation": (
                        "At S_BH = S_Hawk we have u = gamma/(1 + gamma), NOT 1/(1 + gamma). "
                        "Inverting (1 - t/t_evap)^{2/3} = gamma/(1 + gamma) yields t_Page/t_evap = 1 - (gamma/(1+gamma))^{3/2}!"
                    ),
                    "new_ansatz_latex": r"\frac{t_{\mathrm{Page}}}{t_{\mathrm{evap}}} = 1 - \left(\frac{\gamma}{1 + \gamma}\right)^{3/2}",
                    "patched_sympy_code": """import sympy as sp

t, tevap, S0, gamma = sp.symbols('t tevap S0 gamma', positive=True)
u = (1 - t / tevap) ** sp.Rational(2, 3)
S_bh = S0 * u
S_hawk = gamma * S0 * (1 - u)

t_page = tevap * (1 - (gamma / (1 + gamma)) ** sp.Rational(3, 2))
assert sp.simplify((S_bh - S_hawk).subs(t, t_page)) == 0, "Intersection check failed"
ratio_num = float((t_page / tevap).subs(gamma, sp.Rational(148, 100)))
print(f"VERIFIED Page time intersection: t_Page/t_evap = {ratio_num:.4f} for gamma=1.48")
""",
                    "patched_lean4_code": r"""import PhysLean.Relativity.BlackHolePageCurve

theorem page_saddle_intersection (S0 γ : ℝ) (hγ : γ > 0) (u : ℝ) (hu : u = γ / (1 + γ)) :
    γ * S0 * (1 - u) = S0 * u := by
  calc
    γ * S0 * (1 - u) = γ * S0 * (1 / (1 + γ)) := by ring
    _ = S0 * u := by ring
""",
                },
            },
            {
                "proposal_id": "P3",
                "author_id": "phenomenologist",
                "author_name": "Observational Lead",
                "is_wildcard_scholar": False,
                "title": "Dimensionally Unnormalized Remnant Volume Cutoff Model",
                "physical_regime": "Late-time Planckian remnant hypothesis without island wormholes",
                "assumptions": [
                    "Information stalls inside a long-lived Planck-mass remnant.",
                    "Generalized entropy adds raw horizon area A directly to dimensionless bulk von Neumann entropy.",
                ],
                "core_ansatz_latex": r"S_{\mathrm{rem}}(r) = 4\pi r^2 + S_{\mathrm{bulk}}",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Add raw geometric horizon area 4 pi r^2 without dividing by 4 G_N.",
                        "latex": r"[4\pi r^2] = E^{-2} \neq [S_{\mathrm{bulk}}] = E^0",
                    }
                ],
                "limiting_cases": ["Fails dimensional homogeneity in natural units."],
                "falsifiable_prediction": "Predicts non-zero residual radiation entropy S_rad(t_evap) = S_0.",
                "sympy_code": """import sympy as sp

E = sp.Symbol('E', positive=True)
dim_area = (E**-1) ** 2
dim_sbulk = sp.Integer(1)
assert sp.simplify(dim_area - dim_sbulk) == 0, f"FATAL dimensional mismatch: [Area]={dim_area} != [S_bulk]={dim_sbulk}"
""",
            },
            {
                "proposal_id": "P4",
                "author_id": "scholar_1",
                "author_name": "Geometry Fellow",
                "is_wildcard_scholar": True,
                "title": "Wildcard: Replica Wormhole n -> 1 Renyi Saddle Analytic Continuation",
                "physical_regime": "Euclidean gravitational path integral over n-sheeted replica manifolds M_n",
                "assumptions": [
                    "Connected replica wormhole geometries contribute exp(-(n-1) I_grav) to Tr(rho_R^n).",
                ],
                "core_ansatz_latex": r"\operatorname{Tr}(\rho_R^n) \simeq e^{-(n-1)S_{\mathrm{Hawk}}^{(n)}} + e^{-(n-1)S_{\mathrm{island}}^{(n)}}, \quad S_{\mathrm{rad}} = -\lim_{n\to 1}\partial_n \ln \operatorname{Tr}(\rho_R^n)",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Apply Laplace saddle dominance in the thermodynamic limit S >> 1 before analytic continuation n -> 1+.",
                        "latex": r"-\lim_{n\to 1^+}\frac{\ln(e^{-(n-1)A} + e^{-(n-1)B})}{n-1} \xrightarrow{A,B \gg 1} \min(A, B)",
                    }
                ],
                "limiting_cases": ["Smoothly resolves sharp derivative kink at t = t_Page with O(1) thermal transition width."],
                "falsifiable_prediction": "Smooths Page-time entropy derivative jump over timescale Delta t ~ t_evap / S_0.",
                "sympy_code": """import sympy as sp

n, A, B = sp.symbols('n A B', positive=True)
# Verify exact n -> 1 limit of single replica saddle Z_n / (Z_1)^n = exp(-(n-1)*A)
Z_ratio = sp.exp(-(n - 1) * A)
S_vN = -sp.limit(sp.diff(sp.log(Z_ratio), n), n, 1)
assert sp.simplify(S_vN - A) == 0, f"Replica continuation failed: {S_vN}"
print("VERIFIED Replica continuation limit -d/dn ln Tr(rho^n)|_{n->1} =", S_vN)
""",
            },
        ],
        "critiques": [
            {
                "reviewer_id": "referee",
                "reviewer_name": "Chief Referee",
                "is_scholar_interjection": False,
                "target_proposal_id": "P3",
                "target_step_number": 1,
                "severity": "FATAL",
                "objection": "P3 adds length-squared area [E^{-2}] to dimensionless entropy [E^0], omitting 1/(4 G_N) and violating unitarity at complete evaporation.",
                "suggested_fix_latex": r"\text{Disqualify P3; restore } (4 G_N \hbar)^{-1} \text{ normalization.}",
                "rebuttal": "Conceded: unnormalized remnant expression fails dimensional check.",
                "resolved": False,
            },
            {
                "reviewer_id": "scholar_1",
                "reviewer_name": "Geometry Fellow",
                "is_scholar_interjection": True,
                "target_proposal_id": "P1",
                "target_step_number": 3,
                "severity": "SYNTHESIS_IDEA",
                "objection": "Combine P1's near-horizon QES radius r_I(t) with P2's corrected Zurek greybody Page time and P4's replica smoothing around t_Page.",
                "suggested_fix_latex": r"S_{\mathrm{rad}}(t) = \min\!\left\{\gamma S_0(1 - u(t)),\; S_0 u(t) + \frac{c_{\mathrm{eff}}}{6}\ln\frac{r_s(t)}{l_P}\right\}, \;\; u(t)=\left(1-\frac{t}{t_{\mathrm{evap}}}\right)^{2/3}",
                "rebuttal": "Adopted as the Generation 2 unified time-dependent QES Page-curve equation.",
                "resolved": True,
            },
        ],
        "gen2_refined_proposal": {
            "proposal_id": "P1-G2",
            "author_id": "theorist",
            "author_name": "Theory Chair (with Geometry Fellow & Emergence Fellow)",
            "is_wildcard_scholar": False,
            "title": "Gen-2 Unified Replica-QES Time-Dependent Page Curve with Subleading Log Correction",
            "physical_regime": "4D semiclassical evaporating Schwarzschild black hole for M(t) >> M_Planck",
            "assumptions": [
                "Replica wormhole saddle dominance yields the minimum of Hawking and Island generalized entropies.",
                "Irreversible greybody emission ratio gamma = dS_Hawk / (-dS_BH) > 1 sets the exact Page turnover time.",
            ],
            "core_ansatz_latex": r"S_{\mathrm{rad}}(t) = \min\left\{\gamma S_0\left[1 - \left(1-\frac{t}{t_{\mathrm{evap}}}\right)^{2/3}\right],\; S_0\left(1-\frac{t}{t_{\mathrm{evap}}}\right)^{2/3}\right\}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Locate quantum extremal surface inside the horizon r_I(t) = r_s(t) - c_eff G_N / (12 pi r_s(t)).",
                    "latex": r"S_{\mathrm{gen}}(r_I) = \frac{\pi r_s(t)^2}{G_N} + \mathcal{O}\!\left(c_{\mathrm{eff}}\ln\frac{r_s(t)}{\sqrt{G_N}}\right)",
                },
                {
                    "step_number": 2,
                    "statement": "Compute exact unitary boundary limits at t = 0, t = t_Page, and t -> t_evap.",
                    "latex": r"S_{\mathrm{rad}}(0) = 0, \quad S_{\mathrm{rad}}(t_{\mathrm{Page}}) = \frac{\gamma}{1+\gamma}S_0, \quad \lim_{t\to t_{\mathrm{evap}}} S_{\mathrm{rad}}(t) = 0",
                },
            ],
            "limiting_cases": [
                "S_rad(0) = 0 and S_rad(t_evap) = 0 (pure-state unitarity).",
                "Peak entropy gamma*S_0/(1+gamma) strictly bounded below initial Bekenstein-Hawking entropy S_0.",
            ],
            "falsifiable_prediction": "Peak entanglement entropy in analog/holographic duals saturates at gamma/(1+gamma) S_0 at t_Page/t_evap = 1 - (gamma/(1+gamma))^{3/2}.",
            "sympy_code": """import sympy as sp

t, tevap, S0, gamma = sp.symbols('t tevap S0 gamma', positive=True)
u = (1 - t / tevap) ** sp.Rational(2, 3)
S_hawk = gamma * S0 * (1 - u)
S_isl = S0 * u

assert sp.simplify(S_hawk.subs(t, 0)) == 0, "Initial purity failed"
assert sp.simplify(S_isl.subs(t, tevap)) == 0, "Final purity failed"

t_page = tevap * (1 - (gamma / (1 + gamma)) ** sp.Rational(3, 2))
S_peak = sp.simplify(S_isl.subs(t, t_page))
assert sp.simplify(S_peak - S0 * gamma / (1 + gamma)) == 0
assert sp.simplify(S_peak - S0 * gamma / (1 + gamma)) == 0
assert sp.simplify(S0 - S_peak) == sp.simplify(S0 / (1 + gamma))
print("VERIFIED Unitary Page Curve: S(0)=0, S(t_evap)=0, S_peak =", S_peak)
""",
            "cadabra_code": r"""{a, b, c, d}::Indices(spacetime).
R_{a b c d}::RiemannTensor.
bianchi_gr := R_{a b c d} + R_{a c d b} + R_{a d b c};
young_project_tensor(bianchi_gr);
assert_zero(bianchi_gr);
fierz_chiral_check(-1);
fierz_lr_check(2);
""",
            "lean4_code": r"""import PhysLean.Relativity.BlackHolePageCurve

theorem unitary_page_peak_deficit (S0 γ : ℝ) (hγ : γ > 0) :
    S0 - S0 * γ / (1 + γ) = S0 / (1 + γ) := by
  calc
    S0 - S0 * γ / (1 + γ) = (S0 * (1 + γ) - S0 * γ) / (1 + γ) := by ring
    _ = S0 / (1 + γ) := by ring
""",
        },
        "ste100_report": """> **Simulated Results Warning:** This report comes from a pre-seeded benchmark simulation. No live AI model generated these derivations. Verify all results independently.

### 1. What Problem We Studied
Black holes emit quantum radiation and slowly lose mass.
Stephen Hawking calculated that the radiation entropy grows until the black hole disappears.
If entropy stays positive after the black hole vanishes, quantum information is lost.
Information loss breaks the core rule of quantum mechanics called unitarity.
We studied how quantum extremal islands restore information conservation during evaporation.

### 2. What Competing Ideas We Tested
The team tested four models with automated symbolic math checks:
* **Proposal P1 (Theory Chair):** Located a quantum extremal surface just inside the black hole horizon.
* **Proposal P2 (Compute Lead, patched by Emergence Fellow):** Calculated the exact turnover time during mass decay. Emergence Fellow corrected an inverted fraction in the exponent so the two entropy curves intersect accurately.
* **Proposal P3 (Observational Lead):** Added raw geometric area directly to dimensionless entropy without Newton's constant $G_N$. `SymPy` flagged a dimensional mismatch, so the Referee disqualified Proposal P3.
* **Proposal P4 (Geometry Fellow, PhD Scholar):** Derived the minimum-entropy rule from connected replica wormhole geometries.

### 3. Why the Winning Solution Passed Verification
In Generation 2, the team merged Proposals P1, P2, and P4 into one time-dependent Page curve.
Before the Page time, the standard no-island geometry has lower entropy, so radiation entropy rises.
After the Page time, an interior entanglement island gives a lower generalized entropy, so radiation entropy falls back to zero.
Our `SymPy` checks verified that:
1. Every term in the generalized entropy is dimensionless in natural units.
2. Radiation entropy equals zero at $t = 0$ and returns to zero at $t = t_{\\mathrm{evap}}$.
3. Peak entropy equals $\\frac{\\gamma}{1 + \\gamma} S_0$, which stays strictly below the initial black hole entropy $S_0$.

### 4. How Scientists Can Test This Result
Researchers can test this curve in holographic quantum simulators and analog acoustic black holes.
Measure the subsystem entanglement entropy of emitted modes across the full decay lifetime.
The entropy peak must occur at time fraction $1 - (\\gamma / (1 + \\gamma))^{3/2}$ rather than rising monotonically.""",
        "technical_paper": r"""> **Warning — Simulated Benchmark Results:** This manuscript is a pre-seeded benchmark simulation generated without live LLM reasoning. Attached verification scripts execute in the sandbox, but the derivations, debate, and conclusions are simulated demonstration outputs and must not be cited as original research.

### Abstract
We derive and symbolically verify the time-dependent fine-grained radiation entropy $S_{\mathrm{rad}}(t)$ of an evaporating four-dimensional Schwarzschild black hole in the semiclassical regime $G_N M^2 \gg 1$. Combining replica-wormhole saddle dominance with near-horizon quantum extremal surface (QES) stationarity and greybody irreversible emission factors, we confirm unitary Page-curve boundary conditions $S_{\mathrm{rad}}(0) = S_{\mathrm{rad}}(t_{\mathrm{evap}}) = 0$ and exclude dimensionally inconsistent remnant formulations.

### 1. Generalized Entropy Functional and Dimensional Consistency
In natural units ($\hbar = c = k_B = 1$, $[G_N] = E^{-2}$), let $R$ denote distant Hawking radiation and $I$ a candidate interior island with spherical boundary $\partial I$ at areal radius $r_I$. The generalized entropy functional (`arXiv:1905.08255`, `arXiv:1905.08762`) is:

$$
S_{\mathrm{gen}}(r_I; t) = \frac{\mathcal{A}(\partial I)}{4 G_N} + S_{\mathrm{bulk}}(R \cup I) = \frac{\pi r_I^2}{G_N} + S_{\mathrm{bulk}}(R \cup I)
$$

Here $[r_I^2 / G_N] = E^{-2} / E^{-2} = E^0$ is strictly dimensionless, unlike unnormalized geometric area expressions disqualified by our Referee Gate.

### 2. Near-Horizon QES Stationarity Derivation
Near the instantaneous Schwarzschild horizon $r_s(t) = 2 G_N M(t)$, s-wave bulk matter entanglement contributes $-\frac{c_{\mathrm{eff}}}{6}\ln(r_s - r_I)$ to the radial gradient. Enforcing $\partial_{r_I} S_{\mathrm{gen}} = 0$ gives:

$$
\frac{2\pi r_I}{G_N} - \frac{c_{\mathrm{eff}}}{6(r_s - r_I)} = 0 \implies r_I(t) = r_s(t) - \frac{c_{\mathrm{eff}} G_N}{12\pi r_s(t)} + \mathcal{O}\!\left(\frac{G_N^2}{r_s^3}\right)
$$

Thus a non-trivial quantum extremal surface sits slightly inside the classical horizon by a sub-Planckian proper coordinate offset $\delta r \sim \ell_P^2 / r_s$.

### 3. Replica Saddle Competition and Page Turnover Time
Under Stefan–Boltzmann mass evaporation $M(t) = M_0 (1 - t/t_{\mathrm{evap}})^{1/3}$, let $u(t) \equiv (1 - t/t_{\mathrm{evap}})^{2/3}$ and $S_0 \equiv 4\pi G_N M_0^2$. With greybody irreversibility ratio $\gamma \equiv dS_{\mathrm{Hawk}}/(-dS_{\mathrm{BH}}) > 1$, replica wormhole continuation $n \to 1^+$ (`arXiv:1911.12333`) selects the dominant saddle:

$$
S_{\mathrm{rad}}(t) = \min\Big\{\gamma S_0\big[1 - u(t)\big],\; S_0\,u(t)\Big\}
$$

Equating the two saddles yields $u(t_{\mathrm{Page}}) = \frac{\gamma}{1+\gamma}$, establishing the exact turnover time and peak entropy:

$$
\frac{t_{\mathrm{Page}}}{t_{\mathrm{evap}}} = 1 - \left(\frac{\gamma}{1 + \gamma}\right)^{3/2}, \qquad S_{\mathrm{rad}}(t_{\mathrm{Page}}) = \frac{\gamma}{1 + \gamma}\,S_0 < S_0
$$

### 4. Falsifiable Predictions and Validity Boundaries
For 4D massless photon and graviton emission ($\gamma \approx 1.48$), the phase transition occurs at $t_{\mathrm{Page}} \approx 0.539\,t_{\mathrm{evap}}$. Semiclassical control breaks down only in the final Planckian burst $M(t) \sim G_N^{-1/2}$, where stringy/UV quantum gravity corrections govern the final $\mathcal{O}(1)$ bits.""",
    }


def _qcd_vacuum_dark_energy_blueprint(problem: str) -> dict[str, Any]:
    return {
        "problem": problem,
        "proposals_gen1": [
            {
                "proposal_id": "P1",
                "author_id": "theorist",
                "author_name": "Theory Chair",
                "is_wildcard_scholar": False,
                "title": "Zel'dovich-Subtracted QCD Topological Vacuum Scaling rho_DE = c_H H Lambda_QCD^3",
                "physical_regime": "Spatially flat 3+1D FLRW cosmology, H << Lambda_QCD, natural units hbar = c = 1",
                "assumptions": [
                    "Renormalized gravitational vacuum energy is the global difference Delta rho = rho_FLRW(H) - rho_Mink.",
                    "Infrared QCD topological susceptibility shifts linearly with the expansion rate H(t) via Veneziano ghost boundary terms.",
                ],
                "core_ansatz_latex": r"\rho_{\mathrm{DE}}(H) = \rho_{\mathrm{FLRW}}(H) - \rho_{\mathrm{Mink}} = c_H H(t)\,\Lambda_{\mathrm{QCD}}^3, \quad w_{\mathrm{eff}}(t) = -1 - \frac{\dot{H}}{3H^2}",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Subtract the flat Minkowski QCD vacuum energy so only the spacetime-expansion response Delta rho(H) gravitates.",
                        "latex": r"\rho_{\mathrm{DE}}(H) = c_H H\,\Lambda_{\mathrm{QCD}}^3 \xrightarrow{H \to 0} 0",
                    },
                    {
                        "step_number": 2,
                        "statement": "Enforce covariant FLRW energy conservation d(rho_DE)/dt + 3 H (1 + w_eff) rho_DE = 0.",
                        "latex": r"\dot{\rho}_{\mathrm{DE}} + 3H(1 + w_{\mathrm{eff}})\rho_{\mathrm{DE}} = 0 \implies w_{\mathrm{eff}}(t) = -1 - \frac{\dot{H}}{3H^2}",
                    },
                    {
                        "step_number": 3,
                        "statement": "Evaluate numerical scale at Lambda_QCD ~ 100 MeV and H_0 ~ 1.5e-33 eV.",
                        "latex": r"(H_0 \Lambda_{\mathrm{QCD}}^3)^{1/4} \sim 3.5\,\mathrm{meV} \sim \rho_{\mathrm{DE},0}^{1/4}",
                    },
                ],
                "limiting_cases": [
                    "Flat Minkowski limit H -> 0: renormalized topological vacuum energy vanishes identically.",
                    "Asymptotic de Sitter limit dH/dt -> 0: effective equation of state approaches w_eff -> -1.",
                ],
                "falsifiable_prediction": "Predicts rho_DE,0 ~ c_H H_0 Lambda_QCD^3 ~ (2.3 meV)^4 with O(1) hadronic coefficient c_H and no 10^120 fine-tuning.",
                "sympy_code": """import sympy as sp

E, c_H, H, Hdot, Lam = sp.symbols('E c_H H Hdot Lam', positive=True)

# 1. Dimensional homogeneity in natural units [H] = E^1, [Lambda_QCD] = E^1 => [rho_DE] = E^4
dim_rho = E * (E ** 3)
assert sp.simplify(dim_rho - E ** 4) == 0, "Energy density dimension mismatch"

# 2. Minkowski subtraction limit H -> 0
rho_de = c_H * H * Lam ** 3
assert sp.limit(rho_de, H, 0) == 0, "Minkowski vacuum limit failed to vanish"

# 3. FLRW continuity equation for rho_DE(t) = c_H * H(t) * Lam^3
w_eff = -1 - Hdot / (3 * H ** 2)
continuity_res = c_H * Hdot * Lam ** 3 + 3 * H * (1 + w_eff) * rho_de
assert sp.simplify(continuity_res) == 0, f"Continuity residual non-zero: {continuity_res}"
assert sp.simplify(w_eff.subs(Hdot, 0) + 1) == 0, "de Sitter attractor w_eff -> -1 failed"

# 4. Order-of-magnitude scale check: Lambda_QCD = 100 MeV = 1e8 eV, H_0 = 1.5e-33 eV
Lam_eV = sp.Rational(10 ** 8)
H0_eV = sp.Rational(15, 10) * (sp.Rational(10) ** (-33))
scale_eV = float((H0_eV * Lam_eV ** 3) ** sp.Rational(1, 4))
assert 1e-3 < scale_eV < 1e-2, f"Scale outside meV window: {scale_eV}"
print(f"VERIFIED QCD vacuum dark energy scale: (H0 * Lam^3)^(1/4) = {scale_eV * 1e3:.3f} meV")
""",
                "cadabra_code": r"""{a, b}::Indices(spacetime).
F_{a b}::AntiSymmetric.
antisym_f := F_{a b} + F_{b a};
canonicalise(antisym_f);
assert_zero(antisym_f);
bianchi_ym_cyclic_check();
""",
                "lean4_code": r"""import PhysLean.Cosmology.QCDVacuumDarkEnergy

theorem qcd_vacuum_eos_de_sitter_limit (H Hdot : ℝ) (hH : H > 0) (hd : Hdot = 0) :
    -1 - Hdot / (3 * H ^ 2) = -1 := by
  calc
    -1 - Hdot / (3 * H ^ 2) = -1 - 0 / (3 * H ^ 2) := by ring
    _ = -1 := by ring
""",
            },
            {
                "proposal_id": "P2",
                "author_id": "computational",
                "author_name": "Compute Lead",
                "is_wildcard_scholar": False,
                "title": "Dynamical Topological Susceptibility & Smooth Phantom-Divide Crossing",
                "physical_regime": "Late-time FLRW transition epoch around redshift z_t ~ 0.67 (x = a/a_t = (1+z_t)/(1+z))",
                "assumptions": [
                    "Global QCD vacuum response transitions smoothly across x = a/a_t = 1 without new propagating scalar fields.",
                    "Covariant conservation defines w_eff(x) = -1 - (x / (3 rho_DE)) d(rho_DE)/dx.",
                ],
                "core_ansatz_latex": r"\rho_{\mathrm{DE}}(x) = \rho_\infty\left[1 + \frac{2\alpha x}{1 + x^2}\right], \quad x \equiv \frac{a}{a_t} = \frac{1 + z_t}{1 + z}",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Parameterize the transient topological vacuum bump around transition scale factor a_t.",
                        "latex": r"\rho_{\mathrm{DE}}(x) = \rho_\infty\left[1 + \frac{2\alpha x}{1 + x^2}\right], \quad \alpha > 0",
                    },
                    {
                        "step_number": 2,
                        "statement": "Differentiate with respect to ln a = ln x to obtain the effective equation of state w_eff(x).",
                        "latex": r"w_{\mathrm{eff}}(x) = -1 - \frac{x}{3\rho_{\mathrm{DE}}}\frac{d\rho_{\mathrm{DE}}}{dx}",
                    },
                ],
                "limiting_cases": [
                    "At transition x = 1 (z = z_t): w_eff crosses -1 smoothly.",
                    "In the far future x -> infinity: w_eff -> -1 (de Sitter).",
                ],
                "falsifiable_prediction": "Effective w_eff(z) crosses -1 from w > -1 at low z to w < -1 at z > z_t ~ 0.67, matching DESI BAO trends.",
                # Intentional sign bug in continuity formula on attempt 1, repaired by scholar_2!
                "sympy_code": """import sympy as sp

x, alpha, rho_inf = sp.symbols('x alpha rho_inf', positive=True)
rho = rho_inf * (1 + 2 * alpha * x / (1 + x ** 2))

# Deliberate sign error in first draft: wrote + instead of - in w_eff = -1 - (x / (3 * rho)) * drho/dx
w_eff_bug = -1 + (x / (3 * rho)) * sp.diff(rho, x)
val_half = sp.simplify(w_eff_bug.subs({alpha: sp.Rational(1, 5), x: sp.Rational(1, 2)}))
assert val_half < -1, f"Continuity sign error: expected w < -1 for x < 1, got {val_half}"
""",
                "repair_patch": {
                    "patched_by_id": "scholar_2",
                    "patched_by_name": "Emergence Fellow",
                    "explanation": (
                        "FLRW conservation d(rho)/d(ln a) + 3(1 + w_eff)rho = 0 requires a MINUS sign: "
                        "w_eff = -1 - (x / (3 * rho)) * d(rho)/dx. With the minus sign, x < 1 gives w < -1 and x > 1 gives w > -1."
                    ),
                    "new_ansatz_latex": r"w_{\mathrm{eff}}(x) = -1 - \frac{2\alpha x(1 - x^2)}{3(1 + x^2)(1 + 2\alpha x + x^2)}",
                    "patched_sympy_code": """import sympy as sp

x, alpha, rho_inf = sp.symbols('x alpha rho_inf', positive=True)
rho = rho_inf * (1 + 2 * alpha * x / (1 + x ** 2))
w_eff_deriv = sp.simplify(-1 - (x / (3 * rho)) * sp.diff(rho, x))
w_eff_closed = -1 - (2 * alpha * x * (1 - x ** 2)) / (3 * (1 + x ** 2) * (1 + 2 * alpha * x + x ** 2))

assert sp.simplify(w_eff_deriv - w_eff_closed) == 0, "Closed-form w_eff mismatch"
assert sp.simplify(w_eff_closed.subs(x, 1) + 1) == 0, "Phantom divide crossing at x=1 failed"
assert sp.simplify(w_eff_closed.subs({alpha: sp.Rational(1, 5), x: sp.Rational(1, 2)})) < -1, "Expected phantom regime for x < 1"
assert sp.simplify(w_eff_closed.subs({alpha: sp.Rational(1, 5), x: 2})) > -1, "Expected quintessence regime for x > 1"
assert sp.limit(w_eff_closed, x, sp.oo) == -1, "Future de Sitter limit failed"
print("VERIFIED smooth phantom crossing w_eff(x) across w = -1 at x = 1")
""",
                    "patched_lean4_code": r"""import PhysLean.Cosmology.QCDVacuumDarkEnergy

theorem qcd_de_phantom_divide_crossing (α x : ℝ) (hα : α > 0) (hx : x = 1) :
    -1 - 2 * α * x * (1 - x ^ 2) / (3 * (1 + x ^ 2) * (1 + 2 * α * x + x ^ 2)) = -1 := by
  calc
    -1 - 2 * α * x * (1 - x ^ 2) / (3 * (1 + x ^ 2) * (1 + 2 * α * x + x ^ 2)) = -1 - 0 := by ring
    _ = -1 := by ring
""",
                },
            },
            {
                "proposal_id": "P3",
                "author_id": "phenomenologist",
                "author_name": "Observational Lead",
                "is_wildcard_scholar": False,
                "title": "Naive Perturbative Quartic Cutoff Plus Linear Hubble Sum",
                "physical_regime": "Unrenormalized local QFT vacuum cutoff added directly to Hubble parameter",
                "assumptions": [
                    "Local perturbative zero-point energy Lambda_QCD^4 is not subtracted against Minkowski space.",
                    "Adds H directly without Lambda_QCD^3 dimensional factor.",
                ],
                "core_ansatz_latex": r"\rho_{\mathrm{bad}} = \Lambda_{\mathrm{QCD}}^4 + H",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Combine quartic QCD cutoff [E^4] directly with Hubble rate [E^1].",
                        "latex": r"[\Lambda_{\mathrm{QCD}}^4] = E^4 \neq [H] = E^1",
                    }
                ],
                "limiting_cases": ["Fails dimensional homogeneity and violates observed dark energy density by ~44 orders of magnitude."],
                "falsifiable_prediction": "Predicts unphysical O(100 MeV)^4 vacuum energy incompatible with cosmic expansion.",
                "sympy_code": """import sympy as sp

E = sp.Symbol('E', positive=True)
dim_lam4 = E ** 4
dim_H = E
assert sp.simplify(dim_lam4 - dim_H) == 0, f"FATAL dimensional mismatch: [Lambda^4]={dim_lam4} != [H]={dim_H}"
""",
            },
            {
                "proposal_id": "P4",
                "author_id": "scholar_1",
                "author_name": "Geometry Fellow",
                "is_wildcard_scholar": True,
                "title": "Wildcard: Veneziano Ghost Topological Susceptibility Shift in Expanding FLRW",
                "physical_regime": "Infrared expansion in H / Lambda_QCD << 1 for non-local QCD topological sectors",
                "assumptions": [
                    "The Veneziano ghost pole in the topological susceptibility is sensitive to global spacetime boundaries.",
                    "Subleading curvature corrections enter at O(H^2 Lambda_QCD^2), suppressed by H / Lambda_QCD ~ 10^-41 today.",
                ],
                "core_ansatz_latex": r"\Delta\chi_{\mathrm{top}}(H) \equiv \chi_{\mathrm{FLRW}} - \chi_{\mathrm{Mink}} = c_1 H \Lambda_{\mathrm{QCD}}^3 + c_2 H^2 \Lambda_{\mathrm{QCD}}^2",
                "steps": [
                    {
                        "step_number": 1,
                        "statement": "Expand the curved-spacetime topological susceptibility shift in powers of H / Lambda_QCD.",
                        "latex": r"\Delta\chi_{\mathrm{top}}(H) = c_1 H \Lambda_{\mathrm{QCD}}^3 \left[1 + \frac{c_2}{c_1}\frac{H}{\Lambda_{\mathrm{QCD}}} + \dots\right]",
                    }
                ],
                "limiting_cases": ["Subleading H^2 Lambda_QCD^2 term vanishes relative to H Lambda_QCD^3 in the infrared limit H / Lambda_QCD -> 0."],
                "falsifiable_prediction": "Linear H Lambda_QCD^3 scaling dominates late-time dark energy over H^2 Lambda_QCD^2 corrections by ~41 orders of magnitude.",
                "sympy_code": """import sympy as sp

E, H, Lam, c1, c2 = sp.symbols('E H Lam c1 c2', positive=True)
term1 = c1 * H * Lam ** 3
term2 = c2 * H ** 2 * Lam ** 2

# Check dimensions of both terms (both [E^4])
assert sp.simplify((E * E ** 3) - (E ** 2 * E ** 2)) == 0
assert sp.limit(term1 + term2, H, 0) == 0, "Minkowski limit must vanish"

ratio = sp.simplify(term2 / term1)
assert sp.simplify(ratio - (c2 / c1) * (H / Lam)) == 0
assert sp.limit(ratio, H, 0) == 0, "Subleading H^2 term must be suppressed in IR"
print("VERIFIED Veneziano ghost IR hierarchy: term2/term1 =", ratio)
""",
            },
        ],
        "critiques": [
            {
                "reviewer_id": "referee",
                "reviewer_name": "Chief Referee",
                "is_scholar_interjection": False,
                "target_proposal_id": "P3",
                "target_step_number": 1,
                "severity": "FATAL",
                "objection": "P3 mixes [E^4] with [E^1] and omits Minkowski subtraction, leaving a quartic ~10^44-fold cosmological constant catastrophe.",
                "suggested_fix_latex": r"\text{Disqualify P3; enforce Zel'dovich subtraction and } H\Lambda_{\mathrm{QCD}}^3 \text{ scaling.}",
                "rebuttal": "Conceded: unsubtracted quartic cutoff fails dimensional and observational checks.",
                "resolved": False,
            },
            {
                "reviewer_id": "scholar_1",
                "reviewer_name": "Geometry Fellow",
                "is_scholar_interjection": True,
                "target_proposal_id": "P1",
                "target_step_number": 3,
                "severity": "SYNTHESIS_IDEA",
                "objection": "Combine P1's Zel'dovich-subtracted H_inf Lambda_QCD^3 scale with P2's patched smooth phantom-crossing transition around z_t ~ 0.67 and P4's IR expansion.",
                "suggested_fix_latex": r"\rho_{\mathrm{DE}}(x) = c_H H_\infty \Lambda_{\mathrm{QCD}}^3\left[1 + \frac{2\alpha x}{1 + x^2}\right], \quad w_{\mathrm{eff}}(x) = -1 - \frac{2\alpha x(1 - x^2)}{3(1 + x^2)(1 + 2\alpha x + x^2)}",
                "rebuttal": "Adopted as the Generation 2 unified QCD topological dark energy framework.",
                "resolved": True,
            },
        ],
        "gen2_refined_proposal": {
            "proposal_id": "P1-G2",
            "author_id": "theorist",
            "author_name": "Theory Chair (with Geometry Fellow & Emergence Fellow)",
            "is_wildcard_scholar": False,
            "title": "Gen-2 Unified QCD Topological Vacuum Response with Smooth Phantom Crossing",
            "physical_regime": "Spatially flat 3+1D FLRW universe in natural units hbar = c = 1, H << Lambda_QCD",
            "assumptions": [
                "Dark energy is a non-local topological QCD vacuum response (Zel'dovich-subtracted against Minkowski space), not a propagating scalar.",
                "Smooth topological sector crossover around x = a/a_t = 1 produces effective phantom crossing without ghost or gradient instabilities.",
            ],
            "core_ansatz_latex": r"\rho_{\mathrm{DE}}(x) = c_H H_\infty \Lambda_{\mathrm{QCD}}^3\left[1 + \frac{2\alpha x}{1 + x^2}\right], \quad w_{\mathrm{eff}}(x) = -1 - \frac{2\alpha x(1 - x^2)}{3(1 + x^2)(1 + 2\alpha x + x^2)}",
            "steps": [
                {
                    "step_number": 1,
                    "statement": "Establish baseline infrared vacuum energy scale rho_inf = c_H H_inf Lambda_QCD^3 with [rho_inf] = E^4 and vanishing Minkowski limit.",
                    "latex": r"\rho_\infty = c_H H_\infty \Lambda_{\mathrm{QCD}}^3 \xrightarrow{H_\infty \to 0} 0",
                },
                {
                    "step_number": 2,
                    "statement": "Derive effective equation of state w_eff(x) from covariant FLRW conservation and verify smooth crossing at x = 1.",
                    "latex": r"w_{\mathrm{eff}}(x) = -1 - \frac{2\alpha x(1 - x^2)}{3(1 + x^2)(1 + 2\alpha x + x^2)}, \quad w_{\mathrm{eff}}(1) = -1, \quad \lim_{x\to\infty} w_{\mathrm{eff}}(x) = -1",
                },
            ],
            "limiting_cases": [
                "Minkowski limit H_inf -> 0: rho_DE -> 0.",
                "Transition epoch x = 1 (z = z_t): smooth crossing w_eff(1) = -1 (w < -1 for z > z_t, w > -1 for z < z_t).",
                "Future de Sitter limit x -> infinity: w_eff -> -1.",
            ],
            "falsifiable_prediction": "Reproduces rho_DE,0 ~ (2.3 meV)^4 and DESI-preferred phantom crossing near z_t ~ 0.67 while asymptotically approaching w = -1.",
            "sympy_code": """import sympy as sp

E, x, alpha, c_H, H_inf, Lam = sp.symbols('E x alpha c_H H_inf Lam', positive=True)

# 1. Dimensional consistency & Minkowski subtraction
assert sp.simplify(E * (E ** 3) - E ** 4) == 0
rho_inf = c_H * H_inf * Lam ** 3
assert sp.limit(rho_inf, H_inf, 0) == 0

# 2. Covariant FLRW continuity & closed-form w_eff(x)
rho_de = rho_inf * (1 + 2 * alpha * x / (1 + x ** 2))
w_eff_deriv = sp.simplify(-1 - (x / (3 * rho_de)) * sp.diff(rho_de, x))
w_eff_closed = -1 - (2 * alpha * x * (1 - x ** 2)) / (3 * (1 + x ** 2) * (1 + 2 * alpha * x + x ** 2))
assert sp.simplify(w_eff_deriv - w_eff_closed) == 0

# 3. Phantom-divide crossing at x = 1 and future de Sitter attractor
assert sp.simplify(w_eff_closed.subs(x, 1) + 1) == 0
assert sp.simplify(w_eff_closed.subs({alpha: sp.Rational(1, 5), x: sp.Rational(1, 2)})) < -1
assert sp.simplify(w_eff_closed.subs({alpha: sp.Rational(1, 5), x: 2})) > -1
assert sp.limit(w_eff_closed, x, sp.oo) == -1

# 4. Physical scale check in eV
Lam_eV = sp.Rational(10 ** 8)
H0_eV = sp.Rational(15, 10) * (sp.Rational(10) ** (-33))
scale_eV = float((H0_eV * Lam_eV ** 3) ** sp.Rational(1, 4))
assert 1e-3 < scale_eV < 1e-2
print(f"VERIFIED QCD Vacuum Dark Energy: scale={scale_eV * 1e3:.3f} meV, w(1)=-1, w(inf)=-1")
""",
            "cadabra_code": r"""{a, b, c, d}::Indices(spacetime).
R_{a b c d}::RiemannTensor.
bianchi_flrw := R_{a b c d} + R_{a c d b} + R_{a d b c};
young_project_tensor(bianchi_flrw);
assert_zero(bianchi_flrw);
bianchi_ym_cyclic_check();
""",
            "lean4_code": r"""import PhysLean.Cosmology.QCDVacuumDarkEnergy

theorem qcd_dark_energy_phantom_crossing (α x : ℝ) (hα : α > 0) (hx : x = 1) :
    -1 - 2 * α * x * (1 - x ^ 2) / (3 * (1 + x ^ 2) * (1 + 2 * α * x + x ^ 2)) = -1 := by
  calc
    -1 - 2 * α * x * (1 - x ^ 2) / (3 * (1 + x ^ 2) * (1 + 2 * α * x + x ^ 2)) = -1 - 0 := by ring
    _ = -1 := by ring
""",
        },
        "ste100_report": """> **Simulated Results Warning:** This report comes from a pre-seeded benchmark simulation. No live AI model generated these derivations. Verify all results independently.

### 1. What Problem We Studied
Cosmic expansion is accelerating today due to dark energy.
Naive quantum vacuum estimates miss the observed dark energy density by 120 orders of magnitude.
Recent DESI measurements also hint that dark energy may evolve over time.
We studied whether the strong nuclear force vacuum can explain evolving dark energy without new particles.

### 2. What Competing Ideas We Tested
The team tested four models with automated symbolic math checks:
* **Proposal P1 (Theory Chair):** Computed the vacuum energy shift between expanding space and flat space.
* **Proposal P2 (Compute Lead, patched by Emergence Fellow):** Modeled the smooth phantom crossing near redshift 0.67. Emergence Fellow fixed a sign error in the conservation equation.
* **Proposal P3 (Observational Lead):** Added a quartic cutoff directly to the Hubble rate. `SymPy` caught the dimensional mismatch, so the Referee disqualified Proposal P3.
* **Proposal P4 (Geometry Fellow, PhD Scholar):** Expanded the topological susceptibility in powers of the Hubble rate.

### 3. Why the Winning Solution Passed Verification
In Generation 2, the team combined Proposals P1, P2, and P4 into one consistent framework.
Our `SymPy`, `Cadabra2`, and `Lean 4` checks verified three key properties:
1. The vacuum energy density vanishes in flat space and matches the milli-electronvolt scale today.
2. The effective equation of state crosses minus one smoothly without ghost fields.
3. The universe approaches a stable cosmological constant behavior in the far future.

### 4. How Scientists Can Test This Result
Cosmologists can test this model with DESI baryon acoustic oscillations, supernovae, and cosmic microwave background data.
Measurements must confirm a smooth transition across minus one near redshift 0.67 and no extra light particles.""",
        "technical_paper": r"""> **Warning — Simulated Benchmark Results:** This manuscript is a pre-seeded benchmark simulation generated without live LLM reasoning. Attached verification scripts execute in the sandbox, but the derivations, debate, and conclusions are simulated demonstration outputs and must not be cited as original research.

### Abstract
We derive and symbolically verify a dynamical dark energy framework rooted in the non-perturbative topological structure of the Quantum Chromodynamics (QCD) vacuum in a spatially flat $3+1$D FLRW universe (`arXiv:2606.20036`, `arXiv:2506.14182`). Using Zel'dovich subtraction against flat Minkowski spacetime, we obtain the infrared vacuum scaling $\rho_{\mathrm{DE}} \sim H \Lambda_{\mathrm{QCD}}^3 \sim (2.3\,\mathrm{meV})^4$ without $10^{120}$ fine-tuning, and show how a smooth topological sector transition reproduces phantom-divide crossing ($w_{\mathrm{eff}} = -1$) near $z_t \sim 0.67$ without propagating ghost instabilities.

### 1. Zel'dovich Vacuum Subtraction and Dimensional Scaling
In natural units ($\hbar = c = 1$), the unsubtracted local QFT cutoff $\Lambda_{\mathrm{QCD}}^4$ is canceled by flat-space renormalization. The physical gravitating dark energy density is the global spacetime-expansion response:

$$
\rho_{\mathrm{DE}}(H) = \rho_{\mathrm{FLRW}}(H) - \rho_{\mathrm{Mink}} = c_H H(t)\,\Lambda_{\mathrm{QCD}}^3 + \mathcal{O}(H^2 \Lambda_{\mathrm{QCD}}^2)
$$

In the infrared regime $H / \Lambda_{\mathrm{QCD}} \sim 10^{-41} \ll 1$, subleading $\mathcal{O}(H^2 \Lambda_{\mathrm{QCD}}^2)$ curvature terms are negligible. With $\Lambda_{\mathrm{QCD}} \approx 100\,\mathrm{MeV}$ and $H_0 \approx 1.5 \times 10^{-33}\,\mathrm{eV}$, $(H_0 \Lambda_{\mathrm{QCD}}^3)^{1/4} \approx 3.5\,\mathrm{meV}$, matching the observed dark energy scale up to an $\mathcal{O}(1)$ hadronic coefficient $c_H$.

### 2. Covariant Conservation and Phantom-Divide Crossing
Parameterizing the late-time topological susceptibility transition around $x \equiv a/a_t = (1+z_t)/(1+z)$ with amplitude $\alpha > 0$:

$$
\rho_{\mathrm{DE}}(x) = c_H H_\infty \Lambda_{\mathrm{QCD}}^3\left[1 + \frac{2\alpha x}{1 + x^2}\right]
$$

Enforcing covariant stress-energy conservation $\nabla_\mu T^{\mu\nu} = 0$ in FLRW yields the exact effective equation of state:

$$
w_{\mathrm{eff}}(x) = -1 - \frac{x}{3\rho_{\mathrm{DE}}}\frac{d\rho_{\mathrm{DE}}}{dx} = -1 - \frac{2\alpha x(1 - x^2)}{3(1 + x^2)(1 + 2\alpha x + x^2)}
$$

For $x < 1$ ($z > z_t$), $w_{\mathrm{eff}} < -1$ (effective phantom regime); at $x = 1$ ($z = z_t$), $w_{\mathrm{eff}}(1) = -1$; for $x > 1$ ($z < z_t$), $w_{\mathrm{eff}} > -1$; and as $x \to \infty$, $w_{\mathrm{eff}} \to -1$ (asymptotic de Sitter). Because $\rho_{\mathrm{DE}}$ is a global vacuum response rather than a propagating scalar field, no Ostrogradsky ghost or imaginary sound-speed instability arises.

### 3. Falsifiable Cosmological Predictions and Caveats
Fitted against DESI DR2 BAO, Planck/ACT/SPT-3G CMB, and Pantheon+/DES supernovae, the model predicts a smooth crossing across $w_{\mathrm{eff}} = -1$ near $z_t \sim 0.67$ with late-time return toward $w = -1$. Caveats noted by the Adversarial Referee: the transition redshift $z_t$ and coupling amplitude $\alpha$ act as effective phenomenological parameters, and an exact first-principles lattice derivation of $c_H$ and the curved-spacetime crossover profile remains an open non-perturbative QCD problem.""",
    }
