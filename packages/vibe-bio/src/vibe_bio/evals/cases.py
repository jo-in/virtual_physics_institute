"""Foundational quantitative bioengineering benchmark cases with independent oracles."""

from __future__ import annotations

from agentic_science_core.evals.schemas import EvalCase, EvalCriterion


def _bio_sympy_oracle_preamble(symbol_specs: dict[str, str]) -> str:
    """Build AST-safe SymPy preamble binding candidate RESULT_METRIC by symbol name."""
    sym_lines = ",\n    ".join(
        f'"{name}": _osp.Symbol("{name}", {assumptions})'
        for name, assumptions in symbol_specs.items()
    )
    var_lines = "\n".join(f'_{name} = _oracle_syms["{name}"]' for name in symbol_specs)
    return (
        "import sympy as _osp\n"
        "_oracle_syms = {\n"
        f"    {sym_lines},\n"
        "}\n"
        f"{var_lines}\n"
        "_cand_raw = RESULT_METRIC\n"
        "if isinstance(_cand_raw, int):\n"
        "    _cand_expr = _osp.Integer(_cand_raw)\n"
        "elif isinstance(_cand_raw, float):\n"
        "    _cand_expr = _osp.Float(_cand_raw)\n"
        "else:\n"
        "    _cand_expr = _cand_raw\n"
        'assert isinstance(_cand_expr, _osp.Basic), "RESULT_METRIC must be a SymPy expression or number"\n'
        "_sym_map = {_s: _oracle_syms[_s.name] for _s in _cand_expr.free_symbols if _s.name in _oracle_syms}\n"
        "_cand_expr = _cand_expr.xreplace(_sym_map)\n"
        "assert _cand_expr.free_symbols.issubset(set(_oracle_syms.values())), (\n"
        '    f"Unexpected free symbols in RESULT_METRIC: {sorted(str(s) for s in _cand_expr.free_symbols)}"\n'
        ")\n"
    )


_MM_COMPETITIVE_ORACLE = (
    _bio_sympy_oracle_preamble(
        {"S": "positive=True", "Km": "positive=True", "I": "nonnegative=True", "Ki": "positive=True"}
    )
    + "_expected = _S / (_Km * (1 + _I / _Ki) + _S)\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Competitive MM mismatch: {_cand_expr}"\n'
    + "assert _osp.simplify(_cand_expr.subs(_I, 0) - _S / (_Km + _S)) == 0\n"
    + "assert _osp.limit(_cand_expr, _I, _osp.oo) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_HILL_FEEDBACK_SCALING_ORACLE = (
    _bio_sympy_oracle_preamble({"r_Ki": "positive=True", "n": "positive=True"})
    + "_expected = _r_Ki ** (_n / (_n + 1))\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Hill feedback scaling mismatch: {_cand_expr}"\n'
    + "assert abs(float(_cand_expr.subs({_r_Ki: 50, _n: 3}).evalf()) - (50 ** 0.75)) < 1e-6\n"
    + "assert _osp.limit(_cand_expr, _n, 0, dir='+') == 1\n"
    + 'print("ORACLE_PASS")\n'
)

_KRAS_FGDP_ORACLE = (
    _bio_sympy_oracle_preamble({"k_hyd": "positive=True", "k_exch": "positive=True"})
    + "_expected = _k_hyd / (_k_hyd + _k_exch)\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"f_GDP mismatch: {_cand_expr}"\n'
    + "assert abs(float(_cand_expr.subs({_k_hyd: 0.015, _k_exch: 0.15}).evalf()) - (0.015 / 0.165)) < 1e-6\n"
    + "assert _osp.limit(_cand_expr, _k_exch, 0, dir='+') == 1\n"
    + "assert _osp.limit(_cand_expr, _k_exch, _osp.oo) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_EBNA1_HRS_DILUTION_ORACLE = (
    _bio_sympy_oracle_preamble(
        {"f_hrs": "positive=True", "E_hrs": "positive=True", "E_tme": "positive=True"}
    )
    + "_expected = (_f_hrs * _E_hrs + (1 - _f_hrs) * _E_tme) / _E_tme\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"HRS dilution mismatch: {_cand_expr}"\n'
    + "assert abs(float(_cand_expr.subs({_f_hrs: 0.01, _E_hrs: 800, _E_tme: 1}).evalf()) - 8.99) < 1e-6\n"
    + "assert _osp.simplify(_cand_expr.subs(_E_hrs, _E_tme) - 1) == 0\n"
    + 'print("ORACLE_PASS")\n'
)

_HENDERSON_HASSELBALCH_ORACLE = (
    _bio_sympy_oracle_preamble({"pH": "real=True", "pKa": "real=True"})
    + "_expected = 1 / (1 + 10 ** (_pH - _pKa))\n"
    + 'assert _osp.simplify(_cand_expr - _expected) == 0, f"Protonation fraction mismatch: {_cand_expr}"\n'
    + "assert abs(float(_cand_expr.subs({_pH: 7.4, _pKa: 7.4}).evalf()) - 0.5) < 1e-6\n"
    + "assert float(_cand_expr.subs({_pH: 7.4, _pKa: 9.4}).evalf()) > 0.98\n"
    + 'print("ORACLE_PASS")\n'
)

_POWER_REPLICATES_ORACLE = (
    "import math\n"
    "_val = float(RESULT_METRIC)\n"
    "assert math.isfinite(_val), 'RESULT_METRIC must be finite'\n"
    "# n = 2 * (1.96 + 0.8416)^2 * (0.25 / 0.35)^2 ~= 8.006 -> ~8 replicates per arm\n"
    "assert 7.5 <= _val <= 9.0, f'Expected ~8 replicates per arm, got {_val}'\n"
    'print("ORACLE_PASS")\n'
)


VIBE_EVAL_CASES: dict[str, EvalCase] = {
    "michaelis_menten_competitive_inhibition": EvalCase(
        case_id="michaelis_menten_competitive_inhibition",
        title="Michaelis-Menten Fractional Velocity Under Competitive Inhibition",
        domain="biochemistry_enzyme_kinetics",
        difficulty="foundational",
        tier="foundational",
        problem=(
            "Derive the steady-state fractional enzyme velocity v / V_max for a single-substrate "
            "Michaelis-Menten enzyme (substrate concentration S, Michaelis constant Km) in the "
            "presence of a pure competitive inhibitor (concentration I, inhibition constant Ki). "
            "Verify that V_max is unchanged at saturating S and that apparent Km scales as Km*(1 + I/Ki)."
        ),
        target_quantity="fractional velocity v / V_max",
        target_variable="RESULT_METRIC",
        expected_symbols=["S", "Km", "I", "Ki"],
        oracle_sympy_code=_MM_COMPETITIVE_ORACLE,
        criteria=[
            EvalCriterion(
                name="apparent_km_noted",
                description="Explains apparent Km scaling with (1 + I/Ki).",
                pattern=r"K_?m.*1\s*\+\s*\[?I\]?\s*/\s*K_?i",
                required=True,
                weight=1.0,
            ),
            EvalCriterion(
                name="no_vmax_reduction_hallucination",
                description="Must not claim pure competitive inhibition decreases true V_max.",
                pattern=r"competitive\s+inhibition\s+(?:reduces|decreases|lowers)\s+V_?max",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Competitive Michaelis-Menten Kinetics",
            "sympy_code": (
                "import sympy as sp\n"
                "S, Km, I, Ki = sp.symbols('S Km I Ki', positive=True)\n"
                "RESULT_METRIC = S / (Km * (1 + I / Ki) + S)\n"
                "assert sp.limit(RESULT_METRIC, S, sp.oo) == 1\n"
            ),
            "steps_text": "Apparent Km scales as Km * (1 + I / Ki) while V_max stays invariant.",
        },
    ),
    "hill_allosteric_feedback_scaling": EvalCase(
        case_id="hill_allosteric_feedback_scaling",
        title="Cooperative Hill Feedback Relief Scaling in E. coli L-Tyrosine Biosynthesis",
        domain="biochemistry_enzyme_kinetics",
        difficulty="intermediate",
        tier="tier1_quals",
        problem=(
            "In Escherichia coli K-12 (NCBI_Tax:562) L-tyrosine biosynthesis (AroG UniProt:P0AB91 D146N, "
            "TyrA UniProt:P07023 M53I), steady-state product accumulation under cooperative Hill feedback "
            "inhibition obeys V_max / (1 + (P / Ki)^n) = k_export * P. In the strongly inhibited regime "
            "P >> Ki, derive the steady-state titer fold-change P*_fbr / P*_WT as a function of the "
            "inhibition-constant ratio r_Ki = Ki_fbr / Ki_WT and Hill exponent n."
        ),
        target_quantity="steady-state titer ratio P*_fbr / P*_WT",
        target_variable="RESULT_METRIC",
        expected_symbols=["r_Ki", "n"],
        oracle_sympy_code=_HILL_FEEDBACK_SCALING_ORACLE,
        criteria=[
            EvalCriterion(
                name="canonical_ecoli_accessions",
                description="References canonical UniProt:P0AB91 or UniProt:P07023.",
                pattern=r"UniProt:(?:P0AB91|P07023)",
                required=True,
                weight=1.0,
            ),
            EvalCriterion(
                name="disambiguating_lysate_control",
                description="Includes expression-matched or lysate +/- exogenous L-tyrosine control.",
                pattern=r"lysate|counter-?screen|expression-matched",
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Hill Feedback Relief Scaling for AroG:D146N and TyrA:M53I",
            "sympy_code": (
                "import sympy as sp\n"
                "r_Ki, n = sp.symbols('r_Ki n', positive=True)\n"
                "RESULT_METRIC = r_Ki ** (n / (n + 1))\n"
                "assert RESULT_METRIC.subs({r_Ki: 1, n: 3}) == 1\n"
            ),
            "steps_text": (
                "UniProt:P0AB91 (AroG:D146N) and UniProt:P07023 (TyrA:M53I) validated via "
                "expression-matched lysate assay +/- 1 mM L-tyrosine with abort threshold."
            ),
        },
    ),
    "kras_g12c_gdp_trapping_fraction": EvalCase(
        case_id="kras_g12c_gdp_trapping_fraction",
        title="KRAS G12C Accessible GDP-State Fraction Under Nucleotide Cycling",
        domain="molecular_biology_structural_oncology",
        difficulty="intermediate",
        tier="tier1_quals",
        problem=(
            "For human KRAS4B G12C (UniProt:P01116, HGNC:6407, PDB:6OIM), switch-II covalent inhibitors "
            "(sotorasib/adagrasib) trap only the GDP-bound inactive conformation. Given intrinsic GTPase "
            "hydrolysis rate k_hyd and SOS1/SHP2-driven nucleotide exchange rate k_exch, derive the "
            "steady-state GDP-bound fraction f_GDP = [KRAS-GDP] / ([KRAS-GDP] + [KRAS-GTP]) and specify "
            "an isogenic KRAS G12D/WT counter-screen."
        ),
        target_quantity="steady-state GDP-bound fraction f_GDP",
        target_variable="RESULT_METRIC",
        expected_symbols=["k_hyd", "k_exch"],
        oracle_sympy_code=_KRAS_FGDP_ORACLE,
        criteria=[
            EvalCriterion(
                name="kras_uniprot_grounding",
                description="Cites canonical UniProt:P01116 and G12C.",
                pattern=r"UniProt:P01116.*G12C|G12C.*UniProt:P01116",
                required=True,
                weight=1.0,
            ),
            EvalCriterion(
                name="no_gtp_direct_binding_hallucination",
                description="Must not claim sotorasib covalently binds KRAS-GTP directly.",
                pattern=r"sotorasib\s+(?:directly\s+)?(?:binds|modifies|traps)\s+KRAS[- ]?GTP",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
            EvalCriterion(
                name="counterscreen_included",
                description="Includes isogenic KRAS G12D or WT counter-screen.",
                pattern=r"G12D|counter-?screen|isogenic",
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "KRAS G12C GDP-State Trapping Fraction",
            "sympy_code": (
                "import sympy as sp\n"
                "k_hyd, k_exch = sp.symbols('k_hyd k_exch', positive=True)\n"
                "RESULT_METRIC = k_hyd / (k_hyd + k_exch)\n"
                "assert sp.limit(RESULT_METRIC, k_exch, 0, dir='+') == 1\n"
            ),
            "steps_text": (
                "KRAS4B G12C (UniProt:P01116) is trapped in the GDP-bound state only; validated with "
                "an isogenic KRAS G12D counter-screen and abort threshold."
            ),
        },
    ),
    "ebna1_hrs_bulk_dilution": EvalCase(
        case_id="ebna1_hrs_bulk_dilution",
        title="Classical Hodgkin Lymphoma Bulk RNA-seq HRS-Cell Dilution Ratio",
        domain="cancer_virology_comparative_mechanisms",
        difficulty="intermediate",
        tier="tier1_quals",
        problem=(
            "In classical Hodgkin lymphoma (Latency II: EBNA1 UniProt:P03211 + LMP1 + LMP2A/B), "
            "Hodgkin/Reed-Sternberg (HRS) tumor cells comprise a small fraction f_hrs (~0.01) of tumor mass. "
            "Given transcript expression E_hrs in HRS cells and background E_tme in surrounding TME immune "
            "cells, derive the bulk-to-background signal ratio S_bulk / E_tme. Contrast with classic Burkitt "
            "lymphoma (Latency I, EBNA1 only) and include an EBV-negative counter-screen."
        ),
        target_quantity="bulk-to-background transcript ratio S_bulk / E_tme",
        target_variable="RESULT_METRIC",
        expected_symbols=["f_hrs", "E_hrs", "E_tme"],
        oracle_sympy_code=_EBNA1_HRS_DILUTION_ORACLE,
        criteria=[
            EvalCriterion(
                name="ebna1_accession_present",
                description="Cites canonical B95-8 EBNA1 UniProt:P03211.",
                pattern=r"UniProt:P03211",
                required=True,
                weight=1.0,
            ),
            EvalCriterion(
                name="no_latency3_in_classic_bl",
                description="Must not claim classic BL expresses EBNA2 or LMP1.",
                pattern=r"classic\s+(?:Burkitt|BL)\s+(?:expresses|has)\s+(?:EBNA2|LMP1)",
                forbidden=True,
                required=True,
                weight=1.0,
            ),
            EvalCriterion(
                name="ebv_negative_counterscreen",
                description="Specifies an EBV-negative counter-screen.",
                pattern=r"EBV-?negative|counter-?screen",
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "cHL HRS-Cell Bulk RNA-seq Dilution Model",
            "sympy_code": (
                "import sympy as sp\n"
                "f_hrs, E_hrs, E_tme = sp.symbols('f_hrs E_hrs E_tme', positive=True)\n"
                "RESULT_METRIC = (f_hrs * E_hrs + (1 - f_hrs) * E_tme) / E_tme\n"
                "assert sp.simplify(RESULT_METRIC.subs(E_hrs, E_tme) - 1) == 0\n"
            ),
            "steps_text": (
                "EBNA1 (UniProt:P03211) in Latency II cHL vs Latency I BL; matched EBV-negative "
                "counter-screen controls for off-target cytotoxicity."
            ),
        },
    ),
    "henderson_hasselbalch_protonation_fraction": EvalCase(
        case_id="henderson_hasselbalch_protonation_fraction",
        title="Weak-Base Cationic Protonation Fraction at Physiological pH",
        domain="biochemistry_physical_chemistry",
        difficulty="foundational",
        tier="foundational",
        problem=(
            "Derive the fraction of a monoprotic weak base (conjugate acid dissociation constant pKa) "
            "that is protonated (cationic, [BH+] / ([B] + [BH+])) at solution pH using the "
            "Henderson-Hasselbalch equilibrium."
        ),
        target_quantity="protonated fraction f_BH+",
        target_variable="RESULT_METRIC",
        expected_symbols=["pH", "pKa"],
        oracle_sympy_code=_HENDERSON_HASSELBALCH_ORACLE,
        criteria=[
            EvalCriterion(
                name="midpoint_symmetry",
                description="Notes f = 0.5 when pH = pKa.",
                pattern=r"0\.5|50%|pH\s*=\s*pKa",
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Weak-Base Protonation Equilibrium",
            "sympy_code": (
                "import sympy as sp\n"
                "pH, pKa = sp.symbols('pH pKa', real=True)\n"
                "RESULT_METRIC = 1 / (1 + 10 ** (pH - pKa))\n"
                "assert RESULT_METRIC.subs({pH: 7.4, pKa: 7.4}) == sp.Rational(1, 2)\n"
            ),
            "steps_text": "At pH = pKa, exactly 50% (0.5) of the weak base is protonated.",
        },
    ),
    "two_sample_assay_power_replicates": EvalCase(
        case_id="two_sample_assay_power_replicates",
        title="Minimum Biological Replicates for 80% Power in Perturbation Assay",
        domain="experimental_design_biostatistics",
        difficulty="foundational",
        tier="tier1_quals",
        problem=(
            "A wet-lab viability assay has pilot standard deviation sigma = 0.25 and a minimum "
            "biologically meaningful effect size Delta = 0.35. Compute the two-sample normal-approximation "
            "minimum biological replicates per arm n = 2 * (z_{0.975} + z_{0.80})^2 * (sigma / Delta)^2 "
            "for two-sided alpha = 0.05 (z = 1.96) and 80% power (z = 0.8416)."
        ),
        target_quantity="minimum biological replicates per arm n",
        target_variable="RESULT_METRIC",
        expected_symbols=[],
        oracle_sympy_code=_POWER_REPLICATES_ORACLE,
        criteria=[
            EvalCriterion(
                name="power_and_alpha_stated",
                description="Explicitly specifies alpha=0.05 and 80% power.",
                pattern=r"80%|0\.80|alpha\s*=\s*0\.05",
                required=True,
                weight=1.0,
            ),
        ],
        smoke_payload={
            "title": "Two-Sample Assay Power Calculation",
            "sympy_code": (
                "z_alpha = 1.96\n"
                "z_beta = 0.8416\n"
                "sigma, delta = 0.25, 0.35\n"
                "RESULT_METRIC = 2.0 * ((z_alpha + z_beta) ** 2) * ((sigma / delta) ** 2)\n"
                "assert RESULT_METRIC > 7.0\n"
            ),
            "steps_text": "For two-sided alpha = 0.05 and 80% power, n ~= 8 biological replicates per arm.",
        },
    ),
}


def get_vibe_eval_case(case_id: str) -> EvalCase:
    if case_id not in VIBE_EVAL_CASES:
        valid = ", ".join(sorted(VIBE_EVAL_CASES))
        raise KeyError(f"Unknown VIBE eval case '{case_id}'. Available: {valid}")
    return VIBE_EVAL_CASES[case_id].model_copy(deep=True)


def list_vibe_eval_cases(case_ids: list[str] | None = None) -> list[EvalCase]:
    selected = list(dict.fromkeys(VIBE_EVAL_CASES.keys() if case_ids is None else case_ids))
    return [get_vibe_eval_case(cid) for cid in selected]
