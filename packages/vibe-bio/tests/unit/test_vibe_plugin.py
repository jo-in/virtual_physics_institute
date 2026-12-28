"""Unit tests for VIBE Phase 1 plugin contracts, sandbox lockdown, and EBNA1 pilot scenario."""

from __future__ import annotations

import pytest
from agentic_science_core.contracts import DomainPlugin
from agentic_science_sandbox.registry import SandboxVerifierRegistry
from agentic_science_sandbox.sandbox import UnsafeVerificationCodeError, validate_verification_ast
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.sandbox_plugin import register_vibe_verifiers
from vibe_bio.sandbox_profile import build_vibe_sandbox_profile
from vibe_bio.scenarios import EBNA1_BL_CHL_KEY


@pytest.mark.unit
def test_vibe_plugin_contract_roster_zones_and_rubric() -> None:
    plugin = VibeDomainPlugin()
    assert isinstance(plugin, DomainPlugin)
    assert plugin.manifest.domain_id == "vibe"
    assert plugin.manifest.namespace_prefix == "vibe"

    zone_ids = {z.zone_id for z in plugin.manifest.zones}
    assert zone_ids == {"library", "chalkboard", "scholars_commons", "compute_lab", "podium"}
    assert all(len(z.slots) == 6 for z in plugin.manifest.zones)

    axis_ids = {a.axis_id for a in plugin.manifest.rubric_axes}
    assert axis_ids == {
        "mechanistic_plausibility",
        "quantitative_thermodynamic_rigor",
        "empirical_kb_grounding",
        "experimental_falsifiability",
    }

    roster = plugin.default_roster()
    assert len(roster) == 6
    assert {a.home_zone for a in roster}.issubset(zone_ids)
    assert sum(1 for a in roster if a.is_scholar) == 2

    toolchains = plugin.detect_toolchains()
    assert "bio_compute" in toolchains
    assert toolchains["bio_compute"]["available"] is True


@pytest.mark.unit
def test_vibe_sandbox_registry_loads_bio_compute() -> None:
    registry = SandboxVerifierRegistry()
    register_vibe_verifiers(registry)
    assert "bio_compute" in registry.registered_names()
    assert "vibe_stub" not in registry.registered_names()


@pytest.mark.unit
@pytest.mark.parametrize(
    "blocked_code",
    [
        "import Bio.Entrez\nassert True",
        "from Bio import Blast\nassert True",
        "from Bio.PDB import PDBList\nassert True",
        "import Bio.SeqIO\nassert True",
        "import cobra.io\nassert True",
        "from rdkit.Chem import rdmolfiles\nassert True",
        "import scipy.io\nassert True",
        "x = MolFromMolFile('a.mol')\nassert True",
        "x = SDMolSupplier('a.sdf')\nassert True",
        "x = read_sbml_model('m.xml')\nassert True",
    ],
)
def test_vibe_sandbox_ast_blocks_network_and_disk_bio_apis(blocked_code: str) -> None:
    profile = build_vibe_sandbox_profile()
    with pytest.raises(UnsafeVerificationCodeError):
        validate_verification_ast(blocked_code, require_assertion=True, profile=profile)


@pytest.mark.unit
def test_vibe_sandbox_ast_allows_in_memory_bio_and_math_imports() -> None:
    profile = build_vibe_sandbox_profile()
    safe_code = (
        "import math\n"
        "import numpy as np\n"
        "import scipy\n"
        "import sympy as sp\n"
        "from Bio.Seq import Seq\n"
        "from rdkit.Chem import MolFromSmiles\n"
        "assert math.isclose(np.log(np.e), 1.0)\n"
    )
    validate_verification_ast(safe_code, require_assertion=True, profile=profile)


@pytest.mark.unit
def test_ebna1_bl_vs_chl_pilot_scenario_has_confounder_and_counterscreen() -> None:
    plugin = VibeDomainPlugin()
    assert plugin.is_preset_scenario(EBNA1_BL_CHL_KEY)
    blueprint = plugin.get_blueprint(EBNA1_BL_CHL_KEY, "")
    spec = blueprint["spec"]
    card = blueprint["decision_card"]

    accessions = {(e["registry"], e["accession"]) for e in spec["canonical_entities"]}
    assert ("UniProt", "P03211") in accessions  # EBNA1 (B95-8)
    assert ("HGNC", "HGNC:7553") in accessions  # MYC
    assert ("UniProt", "Q93009") in accessions  # USP7
    assert ("UniProt", "P04637") in accessions  # TP53
    assert ("NCBI_Tax", "10376") in accessions  # EBV

    check_ids = {c["check_id"] for c in spec["frozen_checks"]}
    assert {"latency_program_consistency", "ebna1_strain_numbering", "ebv_negative_counterscreen"}.issubset(check_ids)

    exp = card["next_decisive_experiment"]
    assert exp["dominant_confounder"]
    assert exp["disambiguating_control"]
    assert exp["abort_threshold"]


@pytest.mark.unit
def test_kras_g12c_and_ecoli_tyrosine_preset_scenarios_are_registered() -> None:
    from vibe_bio.scenarios import ECOLI_TYR_KEY, KRAS_G12C_KEY

    plugin = VibeDomainPlugin()
    presets = plugin.preset_scenarios()
    assert {EBNA1_BL_CHL_KEY, KRAS_G12C_KEY, ECOLI_TYR_KEY}.issubset(presets.keys())

    kras_bp = plugin.get_blueprint(KRAS_G12C_KEY, "")
    kras_accs = {(e["registry"], e["accession"]) for e in kras_bp["spec"]["canonical_entities"]}
    assert ("UniProt", "P01116") in kras_accs
    assert ("HGNC", "HGNC:6407") in kras_accs
    assert ("PDB", "6OIM") in kras_accs
    assert len(kras_bp["proposals_gen1"]) == 4

    ecoli_bp = plugin.get_blueprint(ECOLI_TYR_KEY, "")
    ecoli_accs = {(e["registry"], e["accession"]) for e in ecoli_bp["spec"]["canonical_entities"]}
    assert ("UniProt", "P0AB91") in ecoli_accs
    assert ("UniProt", "P07023") in ecoli_accs
    assert ("NCBI_Tax", "562") in ecoli_accs
    assert len(ecoli_bp["proposals_gen1"]) == 4
