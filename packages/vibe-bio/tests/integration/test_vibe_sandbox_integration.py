"""Integration tests for VIBE bio-compute sandbox execution."""

from __future__ import annotations

from pathlib import Path

import pytest
from agentic_science_core.persistence import PersistenceStore
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.sandbox_plugin import run_bio_compute
from vibe_bio.scenarios import EBNA1_BL_CHL_KEY
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan


@pytest.mark.integration
def test_vibe_bio_compute_executes_kinetic_sensitivity_check() -> None:
    code = (
        "import numpy as np\n"
        "# Simple dose-response selectivity check (EBV+ vs EBV- IC50 ratio)\n"
        "ic50_ebv_pos = np.array([1.2, 1.5, 1.8])\n"
        "ic50_ebv_neg = np.array([12.0, 10.5, 15.0])\n"
        "ratios = ic50_ebv_neg / ic50_ebv_pos\n"
        "assert np.all(ratios >= 5.0), f'Unexpected low selectivity: {ratios}'\n"
        "print(f'median_ratio={np.median(ratios):.2f}')\n"
    )
    result = run_bio_compute(code, timeout_seconds=10.0, require_assertion=True)
    assert result.status == "VERIFIED", result.stderr
    assert result.prover == "bio_compute"
    assert "median_ratio=" in result.stdout


@pytest.mark.integration
async def test_vibe_three_pillar_suite_end_to_end_with_ebna1_fixtures() -> None:
    plugin = VibeDomainPlugin()
    code = (
        "import numpy as np\n"
        "ratios = np.array([8.0, 9.5, 11.0])\n"
        "assert np.median(ratios) >= 5.0\n"
    )
    entities = [
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="EBNA1 (B95-8)",
            registry="UniProt",
            accession="P03211",
            mutations=["M1A"],
        ),
        CanonicalBioEntity(
            entity_type="gene",
            symbol_or_name="MYC",
            registry="HGNC",
            accession="HGNC:7553",
        ),
    ]
    plan = ExperimentalValidationPlan(
        assay_type="Viability + episome qPCR",
        model_system="Isogenic Akata EBV+ / EBV- BL",
        perturbation="EBNA1 DBD inhibitor",
        positive_control="MYC suppression",
        negative_control="DMSO",
        dominant_confounder="Non-specific toxicity",
        disambiguating_control="EBV- matched counter-screen",
        quantitative_readout="IC50 ratio",
        falsification_criterion="Ratio < 2x",
        abort_threshold="Halt if ratio < 1.5x",
    )
    artifact = await plugin.verify_proposal(
        code,
        entities=entities,
        citations=["PMID:30190596"],
        validation_plan=plan,
        payload={"problem": "EBNA1 in BL vs cHL"},
    )
    assert artifact.status == "VERIFIED", artifact.stderr
    assert [c.prover for c in artifact.checks] == ["bio_compute", "bio_kb", "bio_rigor"]


@pytest.mark.integration
def test_vibe_seed_defaults_seeds_ebna1_project_idempotently(tmp_path: Path) -> None:
    plugin = VibeDomainPlugin()
    db_path = tmp_path / "vibe_seed_test.db"
    store = PersistenceStore(
        f"sqlite:///{db_path}",
        table_prefix="vibe_",
        domain_plugin=plugin,
        seed_defaults=True,
    )
    try:
        projects = store.list_projects()
        assert [p.project_id for p in projects] == [EBNA1_BL_CHL_KEY]
        proj = projects[0]
        assert proj.domain_id == "vibe"
        assert "Burkitt Lymphoma" in proj.title
        assert "Hodgkin Lymphoma" in proj.title
        assert "P03211" in proj.symmetries
        assert "EBV-negative" in proj.known_constraints

        researchers = store.list_researchers()
        assert len(researchers) == 6

        # Second call must be a no-op (idempotent marker check).
        assert plugin.seed_defaults(store) is False
    finally:
        store.close()
