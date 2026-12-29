"""Unit tests for VIBE Pillar 1 sensitivity sweeps and offline stoichiometry, thermodynamic, sequence, and assay helpers."""

from __future__ import annotations

import subprocess  # nosec B404
import sys

import pytest
from agentic_science_sandbox.sandbox import UnsafeVerificationCodeError, validate_verification_ast
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.sandbox_plugin import (
    check_dimensional_consistency,
    check_fba_stoichiometric_feasibility,
    check_molecule_assay_sanity,
    check_orf_and_mutation_indexing,
    check_primer_sanity,
    check_thermodynamic_feasibility,
)
from vibe_bio.sandbox_profile import build_vibe_sandbox_profile
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan
from vibe_bio.verifiers import (
    analyze_parameter_sensitivity_async,
    detect_correlated_parameter_pairs,
    generate_lhs_multipliers,
    run_bio_verification_suite_async,
    validate_smiles_with_rdkit,
)


def _valid_plan() -> ExperimentalValidationPlan:
    return ExperimentalValidationPlan(
        assay_type="Viability + qPCR",
        model_system="Isogenic Akata BL",
        perturbation="EBNA1 inhibitor",
        positive_control="MYC KD",
        negative_control="DMSO",
        dominant_confounder="Off-target toxicity",
        disambiguating_control="EBV-negative counter-screen",
        quantitative_readout="IC50 ratio",
        falsification_criterion="Ratio < 2x",
        abort_threshold="Halt if ratio < 1.5x",
    )


@pytest.mark.unit
def test_detect_correlated_pairs_and_deterministic_lhs() -> None:
    pairs = detect_correlated_parameter_pairs(["k_on", "k_off", "Km", "Vmax", "other"])
    assert ("k_on", "k_off") in pairs
    assert ("Km", "Vmax") in pairs

    draws_a = generate_lhs_multipliers(["k_on", "k_off", "Km"], n_samples=5, log10_span=1.0, seed=123)
    draws_b = generate_lhs_multipliers(["k_on", "k_off", "Km"], n_samples=5, log10_span=1.0, seed=123)
    assert draws_a == draws_b
    assert len(draws_a) == 5
    for draw in draws_a:
        for val in draw.values():
            assert 0.1 <= val <= 10.0


@pytest.mark.unit
async def test_sensitivity_catches_joint_interaction_and_log_space_fragility() -> None:
    # Passes 1D (0.2, 5.0) sweeps (6*0.2=1.2 > 1.0 and 6/5=1.2 > 1.0),
    # but fails under correlated k_on/k_off and LHS joint draws!
    interaction_code = (
        "k_on = 6.0\n"
        "k_off = 1.0\n"
        "RESULT_METRIC = k_on / k_off\n"
        "assert RESULT_METRIC > 1.0\n"
    )
    rep_1d_only = await analyze_parameter_sensitivity_async(
        interaction_code,
        multipliers=(0.2, 5.0),
        log_space_multipliers=(),
        lhs_samples=0,
        include_correlated_pairs=False,
        timeout_seconds=10.0,
    )
    assert rep_1d_only.fragile_to_unknowns is False
    assert rep_1d_only.trust_tier == "UNCERTAINTY_QUANTIFIED"

    rep_multi = await analyze_parameter_sensitivity_async(
        interaction_code,
        multipliers=(0.2, 5.0),
        log_space_multipliers=(),
        lhs_samples=4,
        include_correlated_pairs=True,
        timeout_seconds=10.0,
    )
    assert rep_multi.fragile_to_unknowns is True
    assert rep_multi.interaction_fragile is True
    assert rep_multi.trust_tier == "FRAGILE_TO_UNKNOWNS"
    assert ("k_on", "k_off") in rep_multi.correlated_pairs_swept
    assert any(j.assertion_failed or j.sign_or_threshold_flipped for j in rep_multi.joint_perturbations)

    # Passes 1D (0.2, 5.0) (8*0.2=1.6 > 1.0), but fails log-space 0.1x (8*0.1=0.8 < 1.0).
    log_fragile_code = (
        "affinity_ratio = 8.0\n"
        "RESULT_METRIC = affinity_ratio\n"
        "assert RESULT_METRIC > 1.0\n"
    )
    rep_log = await analyze_parameter_sensitivity_async(
        log_fragile_code,
        multipliers=(0.2, 5.0),
        log_space_multipliers=(0.1, 10.0),
        lhs_samples=0,
        include_correlated_pairs=False,
        timeout_seconds=10.0,
    )
    assert rep_log.fragile_to_unknowns is True
    assert "affinity_ratio" in rep_log.log_space_fragile_parameters

    # 1D-first pruning skips log_order_of_magnitude for params already fragile in local_1d,
    # and max_total_runs caps total perturbation executions.
    rep_pruned = await analyze_parameter_sensitivity_async(
        "k_on = 2.0\nk_off = 1.0\nRESULT_METRIC = k_on / k_off\nassert RESULT_METRIC > 1.0\n",
        multipliers=(0.2, 5.0),
        log_space_multipliers=(0.1, 10.0),
        lhs_samples=4,
        max_total_runs=5,
        timeout_seconds=10.0,
    )
    assert rep_pruned.fragile_to_unknowns is True
    assert all(p.sweep_kind == "local_1d" for p in rep_pruned.perturbations)
    assert rep_pruned.runs_executed <= 5
    assert rep_pruned.budget_exhausted is True


@pytest.mark.unit
async def test_suite_runs_sensitivity_sweep_by_default_and_supports_opt_out() -> None:
    fragile_code = (
        "k_on = 2.0\n"
        "k_off = 1.0\n"
        "RESULT_METRIC = k_on / k_off\n"
        "assert RESULT_METRIC > 1.0\n"
    )
    entities = [
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="EBNA1 (B95-8)",
            registry="UniProt",
            accession="P03211",
        )
    ]
    # Default: run_sensitivity_sweep=True
    artifact_default = await run_bio_verification_suite_async(
        fragile_code,
        entities=entities,
        citations=["PMID:30190596"],
        validation_plan=_valid_plan(),
    )
    assert any(c.prover == "bio_sensitivity" for c in artifact_default.checks)
    assert any("FRAGILE_TO_UNKNOWNS" in w for w in artifact_default.verification_warnings)

    # Plugin verify_proposal also enables sensitivity sweep by default
    plugin = VibeDomainPlugin()
    plugin_artifact = await plugin.verify_proposal(
        "baseline_ratio = 50.0\nRESULT_METRIC = baseline_ratio\nassert RESULT_METRIC > 1.0\n",
        entities=entities,
        citations=["PMID:30190596"],
        validation_plan=_valid_plan(),
    )
    sens_checks = [c for c in plugin_artifact.checks if c.prover == "bio_sensitivity"]
    assert len(sens_checks) == 1
    assert sens_checks[0].status == "VERIFIED"
    assert "UNCERTAINTY_QUANTIFIED" in sens_checks[0].stdout

    # Explicit opt-out
    artifact_opt_out = await run_bio_verification_suite_async(
        fragile_code,
        entities=entities,
        citations=["PMID:30190596"],
        validation_plan=_valid_plan(),
        run_sensitivity_sweep=False,
    )
    assert all(c.prover != "bio_sensitivity" for c in artifact_opt_out.checks)

    # Structured offline sanity checks wired into suite.py
    artifact_offline = await run_bio_verification_suite_async(
        "baseline_ratio = 50.0\nRESULT_METRIC = baseline_ratio\nassert RESULT_METRIC > 1.0\n",
        entities=entities,
        citations=["PMID:30190596"],
        validation_plan=_valid_plan(),
        payload={
            "primers": {"forward": "GCTAGCTAGTCAGTCATGCACG", "reverse": "CGTGCATGACTGACTAGCTAGC"},
            "cds_sequence": "ATGACTGAATATAAACTTGTGGTAGTTGGAGCTGGTTAA",
            "mutations": ["G12C"],
            "thermodynamics": {"delta_g0_prime_kj_mol": -10.0, "expected_direction": "forward"},
        },
        run_sensitivity_sweep=False,
    )
    offline_checks = [c for c in artifact_offline.checks if c.prover == "bio_offline_sanity"]
    assert len(offline_checks) == 1
    assert offline_checks[0].status == "VERIFIED", offline_checks[0].stderr


@pytest.mark.unit
def test_fba_stoichiometric_feasibility_and_elemental_balance() -> None:
    # Simple linear pathway: -> A (R0) -> B (R1) -> out (R2)
    S = [
        [1.0, -1.0, 0.0],  # A
        [0.0, 1.0, -1.0],  # B
    ]
    # Carbon counts: A has 6 C, B has 6 C
    atom_mat = [[6.0, 6.0]]
    res = check_fba_stoichiometric_feasibility(
        S,
        lower_bounds=[0.0, 0.0, 0.0],
        upper_bounds=[10.0, 8.0, 15.0],
        objective=[0.0, 0.0, 1.0],
        reaction_names=["uptake_A", "A_to_B", "export_B"],
        atom_matrix=atom_mat,
        exchange_reaction_indices=(0, 2),
    )
    assert res.feasible is True
    assert res.status == "FEASIBLE"
    assert res.optimal_objective == pytest.approx(8.0)
    assert res.max_mass_balance_residual is not None
    assert res.max_mass_balance_residual <= 1e-7
    assert res.unbalanced_reactions == []

    # Elemental violation: A (6 C) -> B (3 C) without byproduct
    bad_atom_mat = [[6.0, 3.0]]
    res_unbal = check_fba_stoichiometric_feasibility(
        S,
        lower_bounds=[0.0, 0.0, 0.0],
        upper_bounds=[10.0, 8.0, 15.0],
        objective=[0.0, 0.0, 1.0],
        reaction_names=["uptake_A", "A_to_B", "export_B"],
        atom_matrix=bad_atom_mat,
        exchange_reaction_indices=(0, 2),
    )
    assert res_unbal.feasible is False
    assert res_unbal.status == "MASS_BALANCE_VIOLATION"
    assert "A_to_B" in res_unbal.unbalanced_reactions

    # Infeasible bounds: uptake capped at 2.0, export forced >= 5.0
    res_infeas = check_fba_stoichiometric_feasibility(
        S,
        lower_bounds=[0.0, 0.0, 5.0],
        upper_bounds=[2.0, 10.0, 10.0],
    )
    assert res_infeas.feasible is False
    assert res_infeas.status == "INFEASIBLE"


@pytest.mark.unit
def test_dimensional_consistency_helper() -> None:
    ok_rate = check_dimensional_consistency("uM/s", "M/min")
    assert ok_rate.consistent is True
    assert ok_rate.conversion_factor == pytest.approx(6e-5)

    ok_bimol = check_dimensional_consistency("1/(M*s)", "M^-1*s^-1")
    assert ok_bimol.consistent is True
    assert ok_bimol.conversion_factor == pytest.approx(1.0)

    ok_energy = check_dimensional_consistency("kcal/mol", "kJ/mol")
    assert ok_energy.consistent is True
    assert ok_energy.conversion_factor == pytest.approx(4.184)

    mismatch = check_dimensional_consistency("M/s", "1/s")
    assert mismatch.consistent is False
    assert mismatch.conversion_factor is None


@pytest.mark.unit
def test_thermodynamic_feasibility_delta_g_detailed_balance_and_haldane() -> None:
    # Exergonic forward reaction
    ok_res = check_thermodynamic_feasibility(
        delta_g0_prime_kj_mol=-10.0,
        substrate_concs_m={"ATP": 5e-3},
        product_concs_m={"ADP": 0.5e-3, "Pi": 5e-3},
        expected_direction="forward",
        cycle_rate_pairs=[(2.0, 1.0), (3.0, 2.0), (1.0, 3.0)],
    )
    assert ok_res.feasible is True
    assert ok_res.delta_g_kj_mol is not None and ok_res.delta_g_kj_mol < 0.0
    assert ok_res.detailed_balance_ok is True

    # Endergonic forward reaction + Wegscheider cycle violation
    bad_res = check_thermodynamic_feasibility(
        delta_g0_prime_kj_mol=+15.0,
        substrate_concs_m={"S": 1e-3},
        product_concs_m={"P": 1e-2},
        expected_direction="forward",
        cycle_rate_pairs=[(2.0, 1.0), (2.0, 1.0), (2.0, 1.0)],
    )
    assert bad_res.feasible is False
    assert bad_res.detailed_balance_ok is False
    assert any("Forward reaction thermodynamically unfavorable" in v for v in bad_res.violations)
    assert any("Wegscheider" in v for v in bad_res.violations)

    # Haldane check: dG0' = 0 => Keq = 1.0
    haldane_ok = check_thermodynamic_feasibility(
        delta_g0_prime_kj_mol=0.0,
        expected_direction="equilibrium",
        haldane_params={"k_cat_f": 10.0, "k_m_s": 2.0, "k_cat_r": 25.0, "k_m_p": 5.0},
    )
    assert haldane_ok.feasible is True
    assert haldane_ok.haldane_ok is True

    haldane_bad = check_thermodynamic_feasibility(
        delta_g0_prime_kj_mol=0.0,
        expected_direction="any",
        haldane_params={"k_cat_f": 100.0, "k_m_s": 2.0, "k_cat_r": 1.0, "k_m_p": 5.0},
    )
    assert haldane_bad.feasible is False
    assert haldane_bad.haldane_ok is False

    # Extreme concentration exponents stay in log-space without math domain error,
    # and non-finite Haldane parameters are rejected cleanly.
    extreme_q = check_thermodynamic_feasibility(
        delta_g0_prime_kj_mol=0.0,
        substrate_concs_m={"S": 1.0},
        product_concs_m={"P": 1e-200},
        product_stoich={"P": 5.0},
        expected_direction="forward",
    )
    assert extreme_q.feasible is True
    assert extreme_q.reaction_quotient is None
    assert extreme_q.delta_g_kj_mol is not None and extreme_q.delta_g_kj_mol < 0.0

    inf_haldane = check_thermodynamic_feasibility(
        delta_g0_prime_kj_mol=0.0,
        expected_direction="any",
        haldane_params={"k_cat_f": float("inf"), "k_m_s": 2.0, "k_cat_r": 1.0, "k_m_p": 5.0},
    )
    assert inf_haldane.feasible is False
    assert inf_haldane.haldane_ok is False


@pytest.mark.unit
def test_offline_primer_orf_mutation_and_molecule_assay_helpers() -> None:
    # 1. Primer sanity
    good_primer = check_primer_sanity(
        "GCTAGCTAGTCAGTCATGCA",
        reverse_primer_seq="TGCATGACTGACTAGCTAGC",
    )
    assert good_primer.ok is True
    assert good_primer.length == 20
    assert good_primer.gc_percent == pytest.approx(50.0)
    assert good_primer.tm_celsius is not None and 45.0 <= good_primer.tm_celsius <= 70.0
    assert good_primer.tm_diff_celsius == pytest.approx(0.0)

    # Hairpin-forming primer (7 bp inverted repeat GCGCGCG ... CGCGCGC)
    hairpin_primer = check_primer_sanity("GCGCGCGAAAACGCGCGCAA")
    assert hairpin_primer.ok is False
    assert hairpin_primer.hairpin_stem_bp >= 6
    assert any("hairpin" in e.lower() for e in hairpin_primer.errors)

    # 2. ORF & mutation indexing
    # ATG (M) ACT (T) GAA (E) TAT (Y) AAA (K) CTT (L) GTG (V) GTA (V) GTT (V) GGA (G) GCT (A) GGT (G) TAA (*)
    kras_mini_cds = "ATGACTGAATATAAACTTGTGGTAGTTGGAGCTGGTTAA"
    orf_ok = check_orf_and_mutation_indexing(
        cds_sequence=kras_mini_cds,
        mutations=["G12C"],
    )
    assert orf_ok.ok is True
    assert orf_ok.in_frame is True
    assert orf_ok.has_start_codon is True
    assert orf_ok.has_terminal_stop is True
    assert orf_ok.translated_protein == "MTEYKLVVVGAG"
    assert orf_ok.mutation_results[0].valid is True

    orf_mismatch = check_orf_and_mutation_indexing(
        cds_sequence=kras_mini_cds,
        mutations=["A12C"],
    )
    assert orf_mismatch.ok is False
    assert any("Residue mismatch" in e for e in orf_mismatch.errors)

    orf_frameshift = check_orf_and_mutation_indexing(cds_sequence=kras_mini_cds + "A")
    assert orf_frameshift.ok is False
    assert orf_frameshift.in_frame is False

    # 3. Molecule assay sanity (physicochemical / PAINS / covalent warhead)
    aspirin = check_molecule_assay_sanity("CC(=O)Oc1ccccc1C(=O)O", expect_covalent=False)
    assert aspirin.ok is True
    assert aspirin.covalent_warheads == []

    acrylamide = check_molecule_assay_sanity("C=CC(=O)Nc1ccccc1", expect_covalent=False)
    assert acrylamide.ok is False
    assert "acrylamide" in acrylamide.covalent_warheads
    assert any("Unexpected covalent warhead" in e for e in acrylamide.errors)

    acrylamide_cov = check_molecule_assay_sanity("C=CC(=O)Nc1ccccc1", expect_covalent=True)
    assert acrylamide_cov.ok is True
    assert "acrylamide" in acrylamide_cov.covalent_warheads

    ok_smi, _canon, alerts = validate_smiles_with_rdkit("C=CC(=O)Nc1ccccc1")
    assert ok_smi is True
    assert any("acrylamide" in a for a in alerts)

    bad_smi = check_molecule_assay_sanity("C1(CC")
    assert bad_smi.ok is False


@pytest.mark.unit
def test_vibe_sandbox_zero_egress_isolation_and_profile_hardening() -> None:
    # Verify sandbox_plugin & sandbox_helpers load with zero core/HTTP/FastAPI/dotenv imports.
    probe_code = (
        "import sys; "
        "import vibe_bio.sandbox_plugin; "
        "import vibe_bio.sandbox_helpers; "
        "forbidden = {'httpx', 'fastapi', 'dotenv', 'agentic_science_core'}; "
        "loaded = forbidden.intersection(sys.modules); "
        "assert not loaded, f'Forbidden imports loaded: {loaded}'"
    )
    # Argv is [sys.executable, "-c", fixed static probe string] (bandit B603).
    proc = subprocess.run(  # nosec B603
        [sys.executable, "-c", probe_code],
        capture_output=True,
        text=True,
        timeout=15.0,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    # Verify scipy.optimize.linprog and vibe_sandbox_helpers are allowed while vibe_bio and I/O bio APIs are rejected.
    profile = build_vibe_sandbox_profile()
    validate_verification_ast(
        "from scipy.optimize import linprog\n"
        "from vibe_sandbox_helpers import check_dimensional_consistency\n"
        "assert callable(linprog) and callable(check_dimensional_consistency)\n",
        require_assertion=True,
        profile=profile,
    )
    for bad in (
        "import vibe_bio\nassert True",
        "import Bio.AlignIO\nassert True",
        "import Bio.KEGG\nassert True",
        "from Bio.PDB import PDBParser\nassert True",
        "from Bio.PDB import FastMMCIFParser\nassert True",
        "from Bio.PDB import MMCIF2Dict\nassert True",
        "from rdkit.Chem import PandasTools\nassert True",
        "x = MolFromMol2File('a.mol2')\nassert True",
        "x = MolToPDBFile(None, 'a.pdb')\nassert True",
        "x = SmilesMolSupplier('a.smi')\nassert True",
        "x = ForwardSDMolSupplier('a.sdf')\nassert True",
    ):
        with pytest.raises(UnsafeVerificationCodeError):
            validate_verification_ast(bad, require_assertion=True, profile=profile)
