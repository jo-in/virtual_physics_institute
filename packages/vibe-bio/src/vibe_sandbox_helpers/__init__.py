"""Zero-egress, zero-core-dependency offline helpers for VIBE sandbox verification.

Packaged as a standalone top-level module (`vibe_sandbox_helpers`) so LLM-generated
`bio_compute` scripts can import these read-only helpers inside `vibe-sandbox` without
exposing `vibe_bio` or any network/core modules.

Provides deterministic in-memory checks (no network, no disk I/O, no `httpx`/`fastapi`/`dotenv`/
`agentic_science_core` imports):
1. Stoichiometric / FBA mass-balance feasibility (`scipy.optimize.linprog` + `numpy`).
2. Dimensional consistency for biochemical units.
3. Thermodynamic feasibility (Delta G, Wegscheider detailed-balance cycles, Haldane relation).
4. Primer sanity (Tm, GC%, homopolymer, hairpin, 3' self-dimer; Biopython + SantaLucia NN fallback).
5. ORF frame & mutation indexing against reference sequences (Biopython + standard genetic code fallback).
6. Small-molecule assay sanity (RDKit physicochemical/Ro5, PAINS/Brenk, covalent warhead SMARTS + fallback).
"""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field
from scipy.optimize import linprog  # type: ignore[import-untyped]

__all__ = [
    "DimensionalConsistencyResult",
    "MoleculeAssaySanityResult",
    "MutationIndexCheck",
    "OrfMutationSanityResult",
    "PrimerSanityResult",
    "StoichiometricFeasibilityResult",
    "ThermodynamicFeasibilityResult",
    "check_dimensional_consistency",
    "check_fba_stoichiometric_feasibility",
    "check_molecule_assay_sanity",
    "check_orf_and_mutation_indexing",
    "check_primer_sanity",
    "check_thermodynamic_feasibility",
]

# Gas constant in kJ / (mol * K)
_R_KJ_MOL_K = 8.314462618e-3

# Base dimension vector: (Length L, Mass M, Time T, Amount N [mol], Temperature K)
_DimVec = tuple[int, int, int, int, int]

# Maps unit token -> (scale_to_si_base, (L, M, T, N, K))
# SI base here: m, kg, s, mol, K (molarity M = mol / L = 1e3 mol / m^3).
_UNIT_TABLE: dict[str, tuple[float, _DimVec]] = {
    "1": (1.0, (0, 0, 0, 0, 0)),
    "dimensionless": (1.0, (0, 0, 0, 0, 0)),
    # Length
    "m": (1.0, (1, 0, 0, 0, 0)),
    "cm": (1e-2, (1, 0, 0, 0, 0)),
    "mm": (1e-3, (1, 0, 0, 0, 0)),
    "um": (1e-6, (1, 0, 0, 0, 0)),
    "nm": (1e-9, (1, 0, 0, 0, 0)),
    "A": (1e-10, (1, 0, 0, 0, 0)),
    # Volume
    "L": (1e-3, (3, 0, 0, 0, 0)),
    "mL": (1e-6, (3, 0, 0, 0, 0)),
    "uL": (1e-9, (3, 0, 0, 0, 0)),
    "nL": (1e-12, (3, 0, 0, 0, 0)),
    # Mass
    "kg": (1.0, (0, 1, 0, 0, 0)),
    "g": (1e-3, (0, 1, 0, 0, 0)),
    "mg": (1e-6, (0, 1, 0, 0, 0)),
    "ug": (1e-9, (0, 1, 0, 0, 0)),
    "ng": (1e-12, (0, 1, 0, 0, 0)),
    "pg": (1e-15, (0, 1, 0, 0, 0)),
    "Da": (1.66053906660e-27, (0, 1, 0, 0, 0)),
    "kDa": (1.66053906660e-24, (0, 1, 0, 0, 0)),
    # Time
    "s": (1.0, (0, 0, 1, 0, 0)),
    "ms": (1e-3, (0, 0, 1, 0, 0)),
    "us": (1e-6, (0, 0, 1, 0, 0)),
    "min": (60.0, (0, 0, 1, 0, 0)),
    "h": (3600.0, (0, 0, 1, 0, 0)),
    "hr": (3600.0, (0, 0, 1, 0, 0)),
    "day": (86400.0, (0, 0, 1, 0, 0)),
    # Amount
    "mol": (1.0, (0, 0, 0, 1, 0)),
    "mmol": (1e-3, (0, 0, 0, 1, 0)),
    "umol": (1e-6, (0, 0, 0, 1, 0)),
    "nmol": (1e-9, (0, 0, 0, 1, 0)),
    "pmol": (1e-12, (0, 0, 0, 1, 0)),
    "fmol": (1e-15, (0, 0, 0, 1, 0)),
    # Molar concentration (mol / L = 1e3 mol / m^3)
    "M": (1e3, (-3, 0, 0, 1, 0)),
    "mM": (1.0, (-3, 0, 0, 1, 0)),
    "uM": (1e-3, (-3, 0, 0, 1, 0)),
    "nM": (1e-6, (-3, 0, 0, 1, 0)),
    "pM": (1e-9, (-3, 0, 0, 1, 0)),
    "fM": (1e-12, (-3, 0, 0, 1, 0)),
    # Temperature
    "K": (1.0, (0, 0, 0, 0, 1)),
    # Energy (J = kg * m^2 / s^2)
    "J": (1.0, (2, 1, -2, 0, 0)),
    "kJ": (1e3, (2, 1, -2, 0, 0)),
    "cal": (4.184, (2, 1, -2, 0, 0)),
    "kcal": (4184.0, (2, 1, -2, 0, 0)),
    # Frequency
    "Hz": (1.0, (0, 0, -1, 0, 0)),
}

_UNIT_TOKEN_RE = re.compile(r"\s*([A-Za-z0-9_]+|\*\*|[*/()^+-])\s*")

# SantaLucia (1998) unified DNA nearest-neighbor parameters: (dH kcal/mol, dS cal/(mol*K))
_NN_PARAMS: dict[str, tuple[float, float]] = {
    "AA": (-7.9, -22.2),
    "TT": (-7.9, -22.2),
    "AT": (-7.2, -20.4),
    "TA": (-7.2, -21.3),
    "CA": (-8.5, -22.7),
    "TG": (-8.5, -22.7),
    "GT": (-8.4, -22.4),
    "AC": (-8.4, -22.4),
    "CT": (-7.8, -21.0),
    "AG": (-7.8, -21.0),
    "GA": (-8.2, -22.2),
    "TC": (-8.2, -22.2),
    "CG": (-10.6, -27.2),
    "GC": (-9.8, -24.4),
    "GG": (-8.0, -19.9),
    "CC": (-8.0, -19.9),
}
_DNA_COMPLEMENT = str.maketrans("ACGT", "TGCA")

_STANDARD_CODON_TABLE: dict[str, str] = {
    "TTT": "F", "TTC": "F", "TTA": "L", "TTG": "L",
    "TCT": "S", "TCC": "S", "TCA": "S", "TCG": "S",
    "TAT": "Y", "TAC": "Y", "TAA": "*", "TAG": "*",
    "TGT": "C", "TGC": "C", "TGA": "*", "TGG": "W",
    "CTT": "L", "CTC": "L", "CTA": "L", "CTG": "L",
    "CCT": "P", "CCC": "P", "CCA": "P", "CCG": "P",
    "CAT": "H", "CAC": "H", "CAA": "Q", "CAG": "Q",
    "CGT": "R", "CGC": "R", "CGA": "R", "CGG": "R",
    "ATT": "I", "ATC": "I", "ATA": "I", "ATG": "M",
    "ACT": "T", "ACC": "T", "ACA": "T", "ACG": "T",
    "AAT": "N", "AAC": "N", "AAA": "K", "AAG": "K",
    "AGT": "S", "AGC": "S", "AGA": "R", "AGG": "R",
    "GTT": "V", "GTC": "V", "GTA": "V", "GTG": "V",
    "GCT": "A", "GCC": "A", "GCA": "A", "GCG": "A",
    "GAT": "D", "GAC": "D", "GAA": "E", "GAG": "E",
    "GGT": "G", "GGC": "G", "GGA": "G", "GGG": "G",
}

_POINT_MUTATION_RE = re.compile(r"^(?:[A-Za-z0-9_]+:)?([ACDEFGHIKLMNPQRSTVWY])(\d+)([ACDEFGHIKLMNPQRSTVWY*])$")
_SMILES_ALLOWED_RE = re.compile(r"^[A-Za-z0-9@+\-\[\]\(\)\\/=#$%.:*~]+$")

# Canonical covalent warhead SMARTS patterns for RDKit substructure matching.
_COVALENT_WARHEAD_SMARTS: dict[str, str] = {
    "acrylamide": "[CX3]=[CX3][CX3](=[OX1])[NX3]",
    "chloroacetamide": "[Cl][CH2][CX3](=[OX1])[NX3]",
    "vinyl_sulfone": "[CX3]=[CX3][SX4](=[OX1])(=[OX1])",
    "epoxide": "C1OC1",
    "aziridine": "C1NC1",
    "aldehyde": "[CX3H1](=O)[#6]",
    "sulfonyl_fluoride": "[SX4](=[OX1])(=[OX1])F",
    "alpha_haloketone": "[F,Cl,Br,I][CH2][CX3](=[OX1])[#6]",
    "maleimide": "O=C1C=CC(=O)N1",
    "disulfide": "[#16X2]-[#16X2]",
}

# Lightweight regex fallbacks when RDKit is not installed in the local venv.
_COVALENT_WARHEAD_SMILES_FALLBACK: dict[str, re.Pattern[str]] = {
    "acrylamide": re.compile(r"C=CC\(=O\)N|NC\(=O\)C=C"),
    "chloroacetamide": re.compile(r"ClCC\(=O\)N|NC\(=O\)CCl"),
    "vinyl_sulfone": re.compile(r"C=CS\(=O\)\(=O\)|S\(=O\)\(=O\)C=C"),
    "epoxide": re.compile(r"C1OC1"),
    "sulfonyl_fluoride": re.compile(r"S\(=O\)\(=O\)F|FS\(=O\)\(=O\)"),
    "maleimide": re.compile(r"O=C1C=CC\(=O\)N1"),
}

_PAINS_FALLBACK_PATTERNS: dict[str, re.Pattern[str]] = {
    "rhodanine_like": re.compile(r"S=C1NC\(=O\)C\(=C"),
    "quinone_like": re.compile(r"O=C1C=CC\(=O\)C=C1"),
    "catechol_like": re.compile(r"Oc1ccccc1O"),
}


# ---------------------------------------------------------------------------
# Stoichiometric / Mass-Balance & Thermodynamic Feasibility Helpers
# ---------------------------------------------------------------------------


class StoichiometricFeasibilityResult(BaseModel):
    """Result of deterministic FBA / stoichiometric mass-balance verification."""

    feasible: bool
    status: str
    optimal_objective: float | None = None
    fluxes: dict[str, float] = Field(default_factory=dict)
    max_mass_balance_residual: float | None = None
    unbalanced_reactions: list[str] = Field(default_factory=list)
    detail: str = ""


class DimensionalConsistencyResult(BaseModel):
    """Result of deterministic dimensional analysis comparing two biochemical unit expressions."""

    consistent: bool
    lhs_unit: str
    rhs_unit: str
    lhs_dimensions: dict[str, int] = Field(default_factory=dict)
    rhs_dimensions: dict[str, int] = Field(default_factory=dict)
    conversion_factor: float | None = None
    detail: str = ""


class ThermodynamicFeasibilityResult(BaseModel):
    """Result of Delta G, Wegscheider detailed-balance, and Haldane feasibility checks."""

    feasible: bool
    delta_g_kj_mol: float | None = None
    reaction_quotient: float | None = None
    k_eq: float | None = None
    detailed_balance_ratio: float | None = None
    detailed_balance_ok: bool | None = None
    haldane_ok: bool | None = None
    violations: list[str] = Field(default_factory=list)
    detail: str = ""


def check_fba_stoichiometric_feasibility(
    stoichiometry: Sequence[Sequence[float]],
    lower_bounds: Sequence[float],
    upper_bounds: Sequence[float],
    *,
    objective: Sequence[float] | None = None,
    metabolite_names: Sequence[str] | None = None,
    reaction_names: Sequence[str] | None = None,
    atom_matrix: Sequence[Sequence[float]] | None = None,
    exchange_reaction_indices: Sequence[int] = (),
    tol: float = 1e-7,
) -> StoichiometricFeasibilityResult:
    """Verify steady-state FBA feasibility (S v = 0, l <= v <= u) and optional elemental mass balance (A S = 0)."""
    S = np.asarray(stoichiometry, dtype=float)
    if S.ndim != 2 or S.shape[0] == 0 or S.shape[1] == 0:
        return StoichiometricFeasibilityResult(
            feasible=False,
            status="INVALID_INPUT",
            detail="Stoichiometry matrix S must be a non-empty 2D matrix.",
        )
    n_mets, n_rxns = S.shape
    if not np.all(np.isfinite(S)):
        return StoichiometricFeasibilityResult(
            feasible=False,
            status="INVALID_INPUT",
            detail="Stoichiometry matrix S contains non-finite values.",
        )

    lb = np.asarray(lower_bounds, dtype=float)
    ub = np.asarray(upper_bounds, dtype=float)
    if lb.shape != (n_rxns,) or ub.shape != (n_rxns,):
        return StoichiometricFeasibilityResult(
            feasible=False,
            status="INVALID_INPUT",
            detail=f"Bounds must have length {n_rxns} (got lb={lb.shape}, ub={ub.shape}).",
        )
    if not (np.all(np.isfinite(lb)) and np.all(np.isfinite(ub))):
        return StoichiometricFeasibilityResult(
            feasible=False,
            status="INVALID_INPUT",
            detail="Flux bounds must be finite.",
        )
    if np.any(lb > ub):
        return StoichiometricFeasibilityResult(
            feasible=False,
            status="INFEASIBLE",
            detail="At least one reaction has lower_bound > upper_bound.",
        )

    rxn_labels = (
        [str(r) for r in reaction_names]
        if reaction_names is not None and len(reaction_names) == n_rxns
        else [f"R{i}" for i in range(n_rxns)]
    )
    del metabolite_names

    unbalanced: list[str] = []
    if atom_matrix is not None:
        A = np.asarray(atom_matrix, dtype=float)
        if A.ndim != 2 or A.shape[1] != n_mets:
            return StoichiometricFeasibilityResult(
                feasible=False,
                status="INVALID_INPUT",
                detail=f"atom_matrix must have {n_mets} columns matching metabolites (got {A.shape}).",
            )
        exchange_set = set(exchange_reaction_indices)
        balance = A @ S
        for j in range(n_rxns):
            if j in exchange_set:
                continue
            if float(np.max(np.abs(balance[:, j]))) > tol:
                unbalanced.append(rxn_labels[j])

    if objective is not None:
        c_vec = np.asarray(objective, dtype=float)
        if c_vec.shape != (n_rxns,) or not np.all(np.isfinite(c_vec)):
            return StoichiometricFeasibilityResult(
                feasible=False,
                status="INVALID_INPUT",
                detail=f"Objective vector must be finite with length {n_rxns}.",
            )
        # linprog minimizes, so negate to maximize c^T v
        c_lp = -c_vec
    else:
        c_vec = np.zeros(n_rxns, dtype=float)
        c_lp = c_vec

    bounds = [(float(lb[i]), float(ub[i])) for i in range(n_rxns)]
    res = linprog(c=c_lp, A_eq=S, b_eq=np.zeros(n_mets, dtype=float), bounds=bounds, method="highs")

    if not res.success or res.x is None:
        return StoichiometricFeasibilityResult(
            feasible=False,
            status="INFEASIBLE",
            unbalanced_reactions=unbalanced,
            detail=f"FBA linear program did not converge to a feasible steady state: {res.message}",
        )

    flux_vec = np.asarray(res.x, dtype=float)
    residual = float(np.max(np.abs(S @ flux_vec)))
    opt_obj = float(np.dot(c_vec, flux_vec))
    flux_map = {rxn_labels[i]: round(float(flux_vec[i]), 8) for i in range(n_rxns)}

    mass_ok = residual <= tol and not unbalanced
    detail_parts = [f"max|Sv|={residual:.2e}", f"objective={opt_obj:.6g}"]
    if unbalanced:
        detail_parts.append(f"elementally unbalanced internal reactions: {', '.join(unbalanced)}")

    return StoichiometricFeasibilityResult(
        feasible=mass_ok,
        status="FEASIBLE" if mass_ok else "MASS_BALANCE_VIOLATION",
        optimal_objective=round(opt_obj, 8),
        fluxes=flux_map,
        max_mass_balance_residual=residual,
        unbalanced_reactions=unbalanced,
        detail="; ".join(detail_parts),
    )


def _add_dims(a: _DimVec, b: _DimVec, sign: int = 1) -> _DimVec:
    return (
        a[0] + sign * b[0],
        a[1] + sign * b[1],
        a[2] + sign * b[2],
        a[3] + sign * b[3],
        a[4] + sign * b[4],
    )


def _scale_dims(a: _DimVec, exp: int) -> _DimVec:
    return (a[0] * exp, a[1] * exp, a[2] * exp, a[3] * exp, a[4] * exp)


def _parse_unit_expression(expr: str) -> tuple[float, _DimVec]:
    """Parse a biochemical unit expression (e.g., `uM/s`, `1/(M*s)`, `kJ/mol`) into `(scale, dims)`."""
    raw = (expr or "").strip()
    if not raw:
        raise ValueError("Empty unit expression.")
    tokens: list[str] = []
    pos = 0
    while pos < len(raw):
        m = _UNIT_TOKEN_RE.match(raw, pos)
        if m is None:
            raise ValueError(f"Unrecognized character in unit expression {expr!r} at index {pos}.")
        tokens.append(m.group(1))
        pos = m.end()

    idx = 0

    def _peek() -> str | None:
        return tokens[idx] if idx < len(tokens) else None

    def _consume() -> str:
        nonlocal idx
        tok = tokens[idx]
        idx += 1
        return tok

    def _parse_expr() -> tuple[float, _DimVec]:
        scale, dims = _parse_factor()
        while _peek() in ("*", "/"):
            op = _consume()
            r_scale, r_dims = _parse_factor()
            if op == "*":
                scale *= r_scale
                dims = _add_dims(dims, r_dims, 1)
            else:
                scale /= r_scale
                dims = _add_dims(dims, r_dims, -1)
        return scale, dims

    def _parse_factor() -> tuple[float, _DimVec]:
        scale, dims = _parse_atom()
        if _peek() in ("^", "**"):
            _consume()
            sign = 1
            if _peek() == "-":
                _consume()
                sign = -1
            elif _peek() == "+":
                _consume()
            exp_tok = _consume() if _peek() is not None else ""
            if not exp_tok.isdigit():
                raise ValueError(f"Expected integer exponent in unit expression {expr!r}, got {exp_tok!r}.")
            exp = sign * int(exp_tok)
            scale = scale ** exp
            dims = _scale_dims(dims, exp)
        return scale, dims

    def _parse_atom() -> tuple[float, _DimVec]:
        tok = _peek()
        if tok is None:
            raise ValueError(f"Unexpected end of unit expression {expr!r}.")
        if tok == "(":
            _consume()
            val = _parse_expr()
            if _peek() != ")":
                raise ValueError(f"Unmatched '(' in unit expression {expr!r}.")
            _consume()
            return val
        _consume()
        if tok in _UNIT_TABLE:
            return _UNIT_TABLE[tok]
        raise ValueError(f"Unknown unit symbol {tok!r} in {expr!r}.")

    result = _parse_expr()
    if idx != len(tokens):
        raise ValueError(f"Unexpected trailing token {tokens[idx]!r} in {expr!r}.")
    return result


def _dims_to_dict(dims: _DimVec) -> dict[str, int]:
    names = ("L", "M", "T", "N", "K")
    return {k: v for k, v in zip(names, dims, strict=True) if v != 0}


def check_dimensional_consistency(lhs_unit: str, rhs_unit: str) -> DimensionalConsistencyResult:
    """Verify that two biochemical unit expressions share identical base dimensions and compute conversion factor."""
    try:
        l_scale, l_dims = _parse_unit_expression(lhs_unit)
        r_scale, r_dims = _parse_unit_expression(rhs_unit)
    except ValueError as exc:
        return DimensionalConsistencyResult(
            consistent=False,
            lhs_unit=lhs_unit,
            rhs_unit=rhs_unit,
            detail=f"Unit parse error: {exc}",
        )

    consistent = l_dims == r_dims
    factor = (l_scale / r_scale) if consistent else None
    detail = (
        f"Dimensionally consistent: 1 ({lhs_unit}) = {factor:.6g} ({rhs_unit})."
        if consistent and factor is not None
        else f"Dimensional mismatch: {lhs_unit} {_dims_to_dict(l_dims)} != {rhs_unit} {_dims_to_dict(r_dims)}."
    )
    return DimensionalConsistencyResult(
        consistent=consistent,
        lhs_unit=lhs_unit,
        rhs_unit=rhs_unit,
        lhs_dimensions=_dims_to_dict(l_dims),
        rhs_dimensions=_dims_to_dict(r_dims),
        conversion_factor=factor,
        detail=detail,
    )


def check_thermodynamic_feasibility(
    delta_g0_prime_kj_mol: float,
    *,
    substrate_concs_m: Mapping[str, float] | None = None,
    product_concs_m: Mapping[str, float] | None = None,
    substrate_stoich: Mapping[str, float] | None = None,
    product_stoich: Mapping[str, float] | None = None,
    temperature_k: float = 310.15,
    expected_direction: Literal["forward", "reverse", "equilibrium", "any"] = "forward",
    eq_tol_kj_mol: float = 1.0,
    cycle_rate_pairs: Sequence[tuple[float, float]] | None = None,
    detailed_balance_rel_tol: float = 1e-3,
    haldane_params: Mapping[str, float] | None = None,
    haldane_rel_tol: float = 1e-2,
) -> ThermodynamicFeasibilityResult:
    """Check Delta G = Delta G0' + RT ln Q, Wegscheider detailed-balance, and Haldane bounds."""
    violations: list[str] = []
    if not math.isfinite(delta_g0_prime_kj_mol) or not math.isfinite(temperature_k) or temperature_k <= 0.0:
        return ThermodynamicFeasibilityResult(
            feasible=False,
            violations=["Non-finite delta_g0_prime_kj_mol or non-positive temperature_k."],
            detail="Invalid thermodynamic input.",
        )

    # Accumulate ln(Q) directly in log-space to avoid linear-space overflow/underflow.
    ln_q = 0.0
    for name, conc in (product_concs_m or {}).items():
        if not math.isfinite(conc) or conc <= 0.0:
            violations.append(f"Product '{name}' concentration must be positive and finite (got {conc}).")
            continue
        coeff = float((product_stoich or {}).get(name, 1.0))
        if not math.isfinite(coeff):
            violations.append(f"Product '{name}' stoichiometric coefficient must be finite (got {coeff}).")
            continue
        ln_q += coeff * math.log(conc)
    for name, conc in (substrate_concs_m or {}).items():
        if not math.isfinite(conc) or conc <= 0.0:
            violations.append(f"Substrate '{name}' concentration must be positive and finite (got {conc}).")
            continue
        coeff = float((substrate_stoich or {}).get(name, 1.0))
        if not math.isfinite(coeff):
            violations.append(f"Substrate '{name}' stoichiometric coefficient must be finite (got {coeff}).")
            continue
        ln_q -= coeff * math.log(conc)

    if violations or not math.isfinite(ln_q):
        if not violations:
            violations.append("Computed log reaction quotient ln(Q) is non-finite.")
        return ThermodynamicFeasibilityResult(
            feasible=False,
            violations=violations,
            detail="; ".join(violations),
        )

    reaction_q = math.exp(ln_q) if -700.0 <= ln_q <= 700.0 else None
    rt = _R_KJ_MOL_K * temperature_k
    delta_g = delta_g0_prime_kj_mol + rt * ln_q
    exp_arg = max(-500.0, min(500.0, -delta_g0_prime_kj_mol / rt))
    k_eq = math.exp(exp_arg)

    if expected_direction == "forward" and delta_g >= 0.0:
        violations.append(f"Forward reaction thermodynamically unfavorable: dG={delta_g:.3f} kJ/mol >= 0.")
    elif expected_direction == "reverse" and delta_g <= 0.0:
        violations.append(f"Reverse reaction thermodynamically unfavorable: dG={delta_g:.3f} kJ/mol <= 0.")
    elif expected_direction == "equilibrium" and abs(delta_g) > eq_tol_kj_mol:
        violations.append(f"Reaction far from equilibrium: |dG|={abs(delta_g):.3f} > {eq_tol_kj_mol} kJ/mol.")

    db_ratio: float | None = None
    db_ok: bool | None = None
    if cycle_rate_pairs:
        ln_prod = 0.0
        bad_rate = False
        for idx, (kf, kr) in enumerate(cycle_rate_pairs):
            if not (math.isfinite(kf) and math.isfinite(kr) and kf > 0.0 and kr > 0.0):
                violations.append(f"Cycle step {idx} has non-positive or non-finite rate ({kf}, {kr}).")
                bad_rate = True
            else:
                ln_prod += math.log(kf) - math.log(kr)
        if not bad_rate:
            db_ratio = math.exp(max(-700.0, min(700.0, ln_prod)))
            db_ok = abs(db_ratio - 1.0) <= detailed_balance_rel_tol
            if not db_ok:
                violations.append(
                    f"Wegscheider detailed-balance violation: cycle ratio prod(k+/k-)={db_ratio:.6g} != 1 "
                    f"(tol={detailed_balance_rel_tol})."
                )

    haldane_ok: bool | None = None
    if haldane_params is not None:
        required_keys = ("k_cat_f", "k_m_s", "k_cat_r", "k_m_p")
        if not all(
            k in haldane_params and math.isfinite(haldane_params[k]) and haldane_params[k] > 0.0
            for k in required_keys
        ):
            haldane_ok = False
            violations.append("Haldane check requires finite positive k_cat_f, k_m_s, k_cat_r, k_m_p.")
        else:
            k_eq_kinetic = (haldane_params["k_cat_f"] / haldane_params["k_m_s"]) / (
                haldane_params["k_cat_r"] / haldane_params["k_m_p"]
            )
            rel_err = abs(k_eq_kinetic - k_eq) / max(k_eq, 1e-12)
            haldane_ok = math.isfinite(rel_err) and rel_err <= haldane_rel_tol
            if not haldane_ok:
                violations.append(
                    f"Haldane relation mismatch: kinetic Keq={k_eq_kinetic:.4g} vs thermo Keq={k_eq:.4g} "
                    f"(rel_err={rel_err:.3g})."
                )

    feasible = not violations
    q_str = f"{reaction_q:.4g}" if reaction_q is not None else f"exp({ln_q:.2f})"
    detail = (
        f"Thermodynamically feasible: dG={delta_g:.3f} kJ/mol, Q={q_str}, Keq={k_eq:.4g}."
        if feasible
        else "; ".join(violations)
    )
    return ThermodynamicFeasibilityResult(
        feasible=feasible,
        delta_g_kj_mol=round(delta_g, 6),
        reaction_quotient=reaction_q,
        k_eq=k_eq,
        detailed_balance_ratio=db_ratio,
        detailed_balance_ok=db_ok,
        haldane_ok=haldane_ok,
        violations=violations,
        detail=detail,
    )


# ---------------------------------------------------------------------------
# Offline Sequence & Assay Sanity Helpers
# ---------------------------------------------------------------------------


class PrimerSanityResult(BaseModel):
    """Offline primer design sanity check result (Tm, GC%, homopolymer, hairpin, self-dimer)."""

    ok: bool
    sequence: str
    length: int
    gc_percent: float
    tm_celsius: float | None = None
    reverse_tm_celsius: float | None = None
    tm_diff_celsius: float | None = None
    max_homopolymer: int = 0
    hairpin_stem_bp: int = 0
    self_dimer_3p_bp: int = 0
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    engine: str = "pure-python-nn"


class MutationIndexCheck(BaseModel):
    """Outcome of verifying a single point mutation against a reference protein sequence."""

    mutation: str
    valid: bool
    position: int | None = None
    expected_ref: str | None = None
    actual_ref: str | None = None
    alt_aa: str | None = None
    detail: str = ""


class OrfMutationSanityResult(BaseModel):
    """Offline ORF reading-frame, translation, and mutation-indexing check result."""

    ok: bool
    in_frame: bool | None = None
    has_start_codon: bool | None = None
    has_terminal_stop: bool | None = None
    internal_stop_positions: list[int] = Field(default_factory=list)
    translated_protein: str = ""
    mutation_results: list[MutationIndexCheck] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    engine: str = "pure-python-codon"


class MoleculeAssaySanityResult(BaseModel):
    """Offline small-molecule SMILES, physicochemical/Ro5, PAINS/Brenk, and covalent-warhead check."""

    ok: bool
    canonical_smiles: str = ""
    mw: float | None = None
    clogp: float | None = None
    tpsa: float | None = None
    hbd: int | None = None
    hba: int | None = None
    rotatable_bonds: int | None = None
    lipinski_violations: int | None = None
    pains_alerts: list[str] = Field(default_factory=list)
    brenk_alerts: list[str] = Field(default_factory=list)
    covalent_warheads: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    engine: str = "smiles-fallback"


def _revcomp_dna(seq: str) -> str:
    return seq.translate(_DNA_COMPLEMENT)[::-1]


def _compute_tm_santalucia(seq: str, *, na_mm: float = 50.0, dnac_nm: float = 250.0) -> tuple[float, str]:
    """Compute DNA primer melting temperature (C) using Biopython `Tm_NN` or SantaLucia (1998) NN fallback."""
    try:
        from Bio.SeqUtils import MeltingTemp as _mt  # type: ignore[import-not-found]

        tm = float(_mt.Tm_NN(seq, Na=na_mm, dnac1=dnac_nm, dnac2=0.0))
        return round(tm, 2), "biopython-Tm_NN"
    except ImportError:
        pass

    dh = 0.0
    ds = 0.0
    dh += 0.1 if seq[0] in "GC" else 2.3
    ds += -2.8 if seq[0] in "GC" else 4.1
    dh += 0.1 if seq[-1] in "GC" else 2.3
    ds += -2.8 if seq[-1] in "GC" else 4.1
    for i in range(len(seq) - 1):
        pair_h, pair_s = _NN_PARAMS[seq[i : i + 2]]
        dh += pair_h
        ds += pair_s
    na_m = max(na_mm * 1e-3, 1e-6)
    ds_corr = ds + 0.368 * (len(seq) - 1) * math.log(na_m)
    ct = max(dnac_nm * 1e-9, 1e-12)
    r_cal = 1.98720425864083
    tm_k = (dh * 1000.0) / (ds_corr + r_cal * math.log(ct / 4.0))
    return round(tm_k - 273.15, 2), "santalucia-nn-fallback"


def _max_hairpin_stem(seq: str, *, min_loop: int = 3) -> int:
    """Return longest exact inverted-repeat stem (bp) separated by at least `min_loop` nt."""
    n = len(seq)
    best = 0
    for k in range(4, (n - min_loop) // 2 + 1):
        found_k = False
        for i in range(0, n - 2 * k - min_loop + 1):
            stem = seq[i : i + k]
            rc = _revcomp_dna(stem)
            if rc in seq[i + k + min_loop :]:
                best = k
                found_k = True
                break
        if not found_k:
            break
    return best


def _max_3p_self_dimer(seq: str, *, max_check: int = 10) -> int:
    """Return longest contiguous Watson-Crick complementary run involving the 3' tail of `seq`."""
    tail = seq[-min(len(seq), max_check) :]
    best = 0
    for k in range(1, len(tail) + 1):
        suffix = tail[-k:]
        if _revcomp_dna(suffix) in seq:
            best = k
    return best


def check_primer_sanity(
    primer_seq: str,
    *,
    reverse_primer_seq: str | None = None,
    min_len: int = 18,
    max_len: int = 30,
    min_gc: float = 40.0,
    max_gc: float = 60.0,
    min_tm: float = 55.0,
    max_tm: float = 65.0,
    max_tm_diff: float = 5.0,
    max_homopolymer_allowed: int = 4,
    max_hairpin_stem_bp: int = 4,
    max_self_dimer_3p_bp: int = 4,
) -> PrimerSanityResult:
    """Check DNA primer length, GC%, melting temperature (Tm), homopolymers, hairpin, and 3' self-dimer."""
    seq = re.sub(r"\s+", "", (primer_seq or "").upper())
    errors: list[str] = []
    warnings: list[str] = []

    if not seq or any(ch not in "ACGT" for ch in seq):
        return PrimerSanityResult(
            ok=False,
            sequence=seq,
            length=len(seq),
            gc_percent=0.0,
            errors=["Primer sequence must be non-empty and contain only A, C, G, T bases."],
        )

    length = len(seq)
    gc_pct = round(100.0 * sum(1 for c in seq if c in "GC") / length, 2)
    tm_val, engine = _compute_tm_santalucia(seq)

    max_homo = max((len(m.group(0)) for m in re.finditer(r"(A+|C+|G+|T+)", seq)), default=1)
    hairpin_bp = _max_hairpin_stem(seq)
    self_dimer_bp = _max_3p_self_dimer(seq)

    if length < min_len or length > max_len:
        errors.append(f"Primer length {length} nt outside recommended [{min_len}, {max_len}] nt.")
    if gc_pct < min_gc or gc_pct > max_gc:
        warnings.append(f"Primer GC% {gc_pct:.1f}% outside ideal [{min_gc:.0f}%, {max_gc:.0f}%].")
    if tm_val < min_tm or tm_val > max_tm:
        warnings.append(f"Primer Tm {tm_val:.1f} C outside ideal [{min_tm:.0f}, {max_tm:.0f}] C.")
    if max_homo > max_homopolymer_allowed:
        warnings.append(f"Homopolymer run of {max_homo} nt (> {max_homopolymer_allowed} nt) increases slippage risk.")
    if hairpin_bp > max_hairpin_stem_bp:
        errors.append(f"Stable intramolecular hairpin risk detected (stem={hairpin_bp} bp > {max_hairpin_stem_bp} bp).")
    if self_dimer_bp > max_self_dimer_3p_bp:
        warnings.append(f"3' self-dimer complementarity ({self_dimer_bp} bp > {max_self_dimer_3p_bp} bp).")

    rev_tm: float | None = None
    tm_diff: float | None = None
    if reverse_primer_seq is not None:
        rev_seq = re.sub(r"\s+", "", reverse_primer_seq.upper())
        if not rev_seq or any(ch not in "ACGT" for ch in rev_seq):
            errors.append("Reverse primer sequence contains invalid bases.")
        else:
            rev_tm, _ = _compute_tm_santalucia(rev_seq)
            tm_diff = round(abs(tm_val - rev_tm), 2)
            if tm_diff > max_tm_diff:
                errors.append(
                    f"Forward/reverse primer Tm mismatch: |{tm_val:.1f} - {rev_tm:.1f}| = {tm_diff:.1f} C > {max_tm_diff:.1f} C."
                )

    return PrimerSanityResult(
        ok=not errors,
        sequence=seq,
        length=length,
        gc_percent=gc_pct,
        tm_celsius=tm_val,
        reverse_tm_celsius=rev_tm,
        tm_diff_celsius=tm_diff,
        max_homopolymer=max_homo,
        hairpin_stem_bp=hairpin_bp,
        self_dimer_3p_bp=self_dimer_bp,
        warnings=warnings,
        errors=errors,
        engine=engine,
    )


def _translate_dna(dna: str) -> tuple[str, str]:
    """Translate an in-frame DNA CDS string to amino acids (with '*' for stop codons)."""
    try:
        from Bio.Seq import Seq  # type: ignore[import-not-found]

        return str(Seq(dna).translate()), "biopython-Seq"
    except ImportError:
        pass
    aa = [_STANDARD_CODON_TABLE.get(dna[i : i + 3], "X") for i in range(0, len(dna) - (len(dna) % 3), 3)]
    return "".join(aa), "pure-python-codon"


def check_orf_and_mutation_indexing(
    *,
    cds_sequence: str | None = None,
    reference_protein: str | None = None,
    mutations: Sequence[str] = (),
    sequence_start: int = 1,
) -> OrfMutationSanityResult:
    """Verify ORF reading frame, start/stop codons, and 1-based point-mutation residue indexing."""
    errors: list[str] = []
    warnings: list[str] = []
    in_frame: bool | None = None
    has_start: bool | None = None
    has_term_stop: bool | None = None
    internal_stops: list[int] = []
    translated = ""
    engine = "pure-python-codon"

    if cds_sequence is not None:
        dna = re.sub(r"\s+", "", cds_sequence.upper()).replace("U", "T")
        if not dna or any(ch not in "ACGT" for ch in dna):
            errors.append("CDS sequence must be non-empty and contain only A, C, G, T/U bases.")
        else:
            in_frame = (len(dna) % 3) == 0
            if not in_frame:
                errors.append(f"CDS length {len(dna)} nt is not divisible by 3 (frameshift).")
            has_start = len(dna) >= 3 and dna[:3] == "ATG"
            if not has_start:
                warnings.append(f"CDS does not begin with canonical ATG start codon (starts with {dna[:3]!r}).")
            trimmed = dna[: len(dna) - (len(dna) % 3)]
            raw_prot, engine = _translate_dna(trimmed)
            has_term_stop = bool(raw_prot) and raw_prot.endswith("*")
            body_prot = raw_prot[:-1] if has_term_stop else raw_prot
            internal_stops = [i + 1 for i, aa in enumerate(body_prot) if aa == "*"]
            if internal_stops:
                errors.append(f"Premature internal stop codon(s) at 1-based codon position(s): {internal_stops}.")
            translated = body_prot

            if reference_protein is not None:
                ref_clean = re.sub(r"\s+", "", reference_protein.upper()).rstrip("*")
                if ref_clean and translated != ref_clean:
                    errors.append(
                        f"Translated ORF (len={len(translated)}) does not match reference protein (len={len(ref_clean)})."
                    )

    prot_for_muts = (
        re.sub(r"\s+", "", reference_protein.upper()).rstrip("*")
        if reference_protein is not None
        else translated
    )

    mut_checks: list[MutationIndexCheck] = []
    if mutations:
        if not prot_for_muts:
            errors.append("Mutations provided without a reference_protein or translatable cds_sequence.")
        else:
            seq_start = max(1, int(sequence_start))
            seq_end = seq_start + len(prot_for_muts) - 1
            for mut in mutations:
                m = _POINT_MUTATION_RE.match(mut.strip())
                if m is None:
                    msg = f"Malformed point mutation '{mut}'."
                    errors.append(msg)
                    mut_checks.append(MutationIndexCheck(mutation=mut, valid=False, detail=msg))
                    continue
                ref_aa, pos, alt_aa = m.group(1), int(m.group(2)), m.group(3)
                idx = pos - seq_start
                if idx < 0 or idx >= len(prot_for_muts):
                    msg = f"Mutation {mut} out of range for reference span {seq_start}..{seq_end}."
                    errors.append(msg)
                    mut_checks.append(
                        MutationIndexCheck(
                            mutation=mut,
                            valid=False,
                            position=pos,
                            expected_ref=ref_aa,
                            alt_aa=alt_aa,
                            detail=msg,
                        )
                    )
                    continue
                actual_aa = prot_for_muts[idx]
                if actual_aa != ref_aa:
                    msg = f"Residue mismatch at pos {pos}: reference has '{actual_aa}', mutation expects '{ref_aa}'."
                    errors.append(msg)
                    mut_checks.append(
                        MutationIndexCheck(
                            mutation=mut,
                            valid=False,
                            position=pos,
                            expected_ref=ref_aa,
                            actual_ref=actual_aa,
                            alt_aa=alt_aa,
                            detail=msg,
                        )
                    )
                else:
                    mut_checks.append(
                        MutationIndexCheck(
                            mutation=mut,
                            valid=True,
                            position=pos,
                            expected_ref=ref_aa,
                            actual_ref=actual_aa,
                            alt_aa=alt_aa,
                            detail=f"Confirmed {actual_aa}{pos} -> {alt_aa}.",
                        )
                    )

    return OrfMutationSanityResult(
        ok=not errors,
        in_frame=in_frame,
        has_start_codon=has_start,
        has_terminal_stop=has_term_stop,
        internal_stop_positions=internal_stops,
        translated_protein=translated,
        mutation_results=mut_checks,
        warnings=warnings,
        errors=errors,
        engine=engine,
    )


def _balanced_smiles_delimiters(smiles: str) -> bool:
    paren = 0
    bracket = 0
    for ch in smiles:
        if ch == "(":
            paren += 1
        elif ch == ")":
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            bracket -= 1
        if paren < 0 or bracket < 0:
            return False
    return paren == 0 and bracket == 0


@functools.lru_cache(maxsize=2)
def _get_rdkit_filter_catalog(catalog_name: Literal["PAINS", "BRENK"]) -> Any:
    """Return a cached RDKit `FilterCatalog` instance for PAINS or BRENK alerts."""
    from rdkit.Chem import FilterCatalog

    params = FilterCatalog.FilterCatalogParams()
    cat_enum = (
        FilterCatalog.FilterCatalogParams.FilterCatalogs.PAINS
        if catalog_name == "PAINS"
        else FilterCatalog.FilterCatalogParams.FilterCatalogs.BRENK
    )
    params.AddCatalog(cat_enum)
    return FilterCatalog.FilterCatalog(params)


def check_molecule_assay_sanity(
    smiles: str,
    *,
    expect_covalent: bool | None = None,
    max_mw: float = 500.0,
    max_clogp: float = 5.0,
    max_tpsa: float = 140.0,
) -> MoleculeAssaySanityResult:
    """Offline in-memory small-molecule physicochemical, PAINS/Brenk, and covalent-warhead sanity check.

    Advisory structural/physicochemical alerts (PAINS, Brenk, Ro5/TPSA bounds) are recorded as `warnings`,
    while invalid SMILES or explicit `expect_covalent` contract mismatches are recorded as `errors` (`ok=False`).
    """
    raw = (smiles or "").strip()
    if not raw:
        return MoleculeAssaySanityResult(ok=False, errors=["Empty SMILES string."])

    errors: list[str] = []
    warnings: list[str] = []
    pains_alerts: list[str] = []
    brenk_alerts: list[str] = []
    warheads: list[str] = []

    try:
        from rdkit import Chem
        from rdkit.Chem import Descriptors, rdMolDescriptors

        mol = Chem.MolFromSmiles(raw)
        if mol is None:
            return MoleculeAssaySanityResult(
                ok=False,
                errors=[f"Invalid SMILES or valence error: {raw!r}."],
                engine="rdkit",
            )
        canonical = str(Chem.MolToSmiles(mol, canonical=True))
        mw = round(float(Descriptors.MolWt(mol)), 2)
        clogp = round(float(Descriptors.MolLogP(mol)), 2)
        tpsa = round(float(rdMolDescriptors.CalcTPSA(mol)), 2)
        hbd = int(rdMolDescriptors.CalcNumHBD(mol))
        hba = int(rdMolDescriptors.CalcNumHBA(mol))
        rotb = int(rdMolDescriptors.CalcNumRotatableBonds(mol))
        ro5_violations = int(mw > 500.0) + int(clogp > 5.0) + int(hbd > 5) + int(hba > 10)

        if mw > max_mw:
            warnings.append(f"Molecular weight {mw:.1f} Da exceeds threshold {max_mw:.1f} Da.")
        if clogp > max_clogp:
            warnings.append(f"cLogP {clogp:.2f} exceeds threshold {max_clogp:.2f}.")
        if tpsa > max_tpsa:
            warnings.append(f"TPSA {tpsa:.1f} A^2 exceeds threshold {max_tpsa:.1f} A^2 (permeability risk).")

        for cat_name, bucket in (("PAINS", pains_alerts), ("BRENK", brenk_alerts)):
            catalog = _get_rdkit_filter_catalog(cat_name)
            for match in catalog.GetMatches(mol):
                desc = str(match.GetDescription()).strip()
                if desc and desc not in bucket:
                    bucket.append(desc)

        for wh_name, smarts in _COVALENT_WARHEAD_SMARTS.items():
            patt = Chem.MolFromSmarts(smarts)
            if patt is not None and mol.HasSubstructMatch(patt):
                warheads.append(wh_name)

        if pains_alerts:
            warnings.append(f"PAINS structural alert(s): {', '.join(pains_alerts)}.")
        if brenk_alerts:
            warnings.append(f"Brenk structural alert(s): {', '.join(brenk_alerts)}.")
        if expect_covalent is False and warheads:
            errors.append(f"Unexpected covalent warhead(s) for non-covalent hypothesis: {', '.join(warheads)}.")
        elif expect_covalent is True and not warheads:
            errors.append("Expected covalent warhead not detected in SMILES.")

        return MoleculeAssaySanityResult(
            ok=not errors,
            canonical_smiles=canonical,
            mw=mw,
            clogp=clogp,
            tpsa=tpsa,
            hbd=hbd,
            hba=hba,
            rotatable_bonds=rotb,
            lipinski_violations=ro5_violations,
            pains_alerts=pains_alerts,
            brenk_alerts=brenk_alerts,
            covalent_warheads=warheads,
            warnings=warnings,
            errors=errors,
            engine="rdkit",
        )
    except ImportError:
        pass

    # Pure-Python offline fallback when RDKit is not installed.
    if not _SMILES_ALLOWED_RE.match(raw) or not _balanced_smiles_delimiters(raw):
        return MoleculeAssaySanityResult(
            ok=False,
            errors=[f"Invalid SMILES syntax: {raw!r}."],
            engine="smiles-fallback",
        )

    for wh_name, rx in _COVALENT_WARHEAD_SMILES_FALLBACK.items():
        if rx.search(raw):
            warheads.append(wh_name)
    for alert_name, rx in _PAINS_FALLBACK_PATTERNS.items():
        if rx.search(raw):
            pains_alerts.append(alert_name)

    if pains_alerts:
        warnings.append(f"Fallback PAINS-like alert(s): {', '.join(pains_alerts)}.")
    if expect_covalent is False and warheads:
        errors.append(f"Unexpected covalent warhead(s) for non-covalent hypothesis: {', '.join(warheads)}.")
    elif expect_covalent is True and not warheads:
        errors.append("Expected covalent warhead not detected in SMILES.")

    return MoleculeAssaySanityResult(
        ok=not errors,
        canonical_smiles=raw,
        pains_alerts=pains_alerts,
        brenk_alerts=brenk_alerts,
        covalent_warheads=warheads,
        warnings=warnings,
        errors=errors,
        engine="smiles-fallback",
    )
