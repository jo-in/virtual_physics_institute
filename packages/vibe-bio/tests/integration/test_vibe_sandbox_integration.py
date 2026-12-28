"""Integration tests for VIBE bio-compute sandbox execution."""

from __future__ import annotations

from pathlib import Path

import pytest
from agentic_science_core.persistence import PersistenceStore
from vibe_bio.plugin import VibeDomainPlugin
from vibe_bio.sandbox_plugin import run_bio_compute
from vibe_bio.scenarios import EBNA1_BL_CHL_KEY, ECOLI_TYR_KEY, KRAS_G12C_KEY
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
        assert {p.project_id for p in projects} == {EBNA1_BL_CHL_KEY, KRAS_G12C_KEY, ECOLI_TYR_KEY}
        by_id = {p.project_id: p for p in projects}
        proj = by_id[EBNA1_BL_CHL_KEY]
        assert proj.domain_id == "vibe"
        assert "Burkitt Lymphoma" in proj.title
        assert "Hodgkin Lymphoma" in proj.title
        assert "P03211" in proj.symmetries
        assert "EBV-negative" in proj.known_constraints
        assert by_id[KRAS_G12C_KEY].domain_id == "vibe"
        assert by_id[ECOLI_TYR_KEY].domain_id == "vibe"

        researchers = store.list_researchers()
        assert len(researchers) == 6

        # Second call must be a no-op (idempotent marker check).
        assert plugin.seed_defaults(store) is False
    finally:
        store.close()


@pytest.mark.integration
def test_vibe_mechanism_dag_and_reference_extraction_persist_roundtrip(tmp_path: Path) -> None:
    from agentic_science_core.schemas import LiteratureReference

    plugin = VibeDomainPlugin()
    db_path = tmp_path / "vibe_persist_test.db"
    store = PersistenceStore(
        f"sqlite:///{db_path}",
        table_prefix="vibe_",
        domain_plugin=plugin,
        seed_defaults=True,
    )
    try:
        dag = plugin.parse_lemma_plan_payload(
            {
                "conventions": {"units": "Homo sapiens (NCBI_Tax:9606)"},
                "lemmas": [
                    {
                        "lemma_id": "M1",
                        "stage": "molecular_event",
                        "title": "Binding",
                        "statement": "Compute occupancy",
                        "depends_on": [],
                        "exported_expr_name": "occ",
                    },
                    {
                        "lemma_id": "M2",
                        "stage": "assay_readout",
                        "title": "Selectivity",
                        "statement": "Compute selectivity",
                        "depends_on": ["M1"],
                        "exported_expr_name": "RESULT_METRIC",
                    },
                ],
            },
            session_id="vibe-dag-rt",
        )
        assert dag is not None
        dag.nodes["M1"].sympy_code = "occ = 0.8\nassert occ > 0"
        dag.nodes["M1"].verification_status = "VERIFIED"
        dag.nodes["M2"].sympy_code = "RESULT_METRIC = occ * 10\nassert RESULT_METRIC == 8.0"
        dag.nodes["M2"].verification_status = "VERIFIED"

        composed = dag.compose_final_proposal_code(require_all_verified=True)
        assert "occ = 0.8" in composed
        assert "RESULT_METRIC = occ * 10" in composed

        store.save_lemma_graph(dag)
        loaded_dag = store.load_lemma_graph("vibe-dag-rt")
        assert loaded_dag is not None
        assert set(loaded_dag.nodes.keys()) == {"M1", "M2"}
        assert loaded_dag.nodes["M1"].verification_status == "VERIFIED"

        paper = LiteratureReference(
            arxiv_id="PMID:30190596",
            title="EBNA1 (UniProt:P03211) inhibition in Burkitt lymphoma",
            authors=["Messick TE"],
            published="2019",
            primary_category="bio:MED",
            summary="Selective EBNA1 inhibition with MYC (HGNC:7553) controls.",
            url="https://pubmed.ncbi.nlm.nih.gov/30190596/",
            reference_id="30190596",
        )
        ext = plugin.deserialize_reference_extraction(
            {
                "reference_id": paper.reference_id,
                "identifier": paper.arxiv_id,
                "title": paper.title,
                "authors": paper.authors,
                "published": paper.published,
                "url": paper.url,
                "summary": paper.summary,
                "extracted_entities": ["UniProt:P03211", "HGNC:HGNC:7553"],
            }
        )
        store.save_reference_extraction(ext)
        loaded_ext = store.load_reference_extraction("30190596")
        assert loaded_ext is not None
        assert loaded_ext.identifier == "PMID:30190596"
        assert "UniProt:P03211" in loaded_ext.extracted_entities
    finally:
        store.close()


@pytest.mark.e2e
@pytest.mark.parametrize("scenario_key", [EBNA1_BL_CHL_KEY, KRAS_G12C_KEY, ECOLI_TYR_KEY])
async def test_vibe_benchmark_deliberation_session_end_to_end(
    tmp_path: Path, scenario_key: str
) -> None:
    from agentic_science_core.orchestrator import DeliberationSession
    from agentic_science_core.schemas import LLMConfig, PhaseId

    plugin = VibeDomainPlugin()
    db_path = tmp_path / f"vibe_e2e_{scenario_key}.db"
    store = PersistenceStore(
        f"sqlite:///{db_path}",
        table_prefix="vibe_",
        domain_plugin=plugin,
        seed_defaults=True,
    )

    async def _empty_lit(_q: str, _n: int) -> list[object]:
        return []

    scenario_problem = plugin.preset_scenarios()[scenario_key]["problem"]
    try:
        session = DeliberationSession(
            problem=scenario_problem,
            scenario_key=scenario_key,
            budget_per_agent=12,
            max_generations=1,
            search_mode="standard",
            llm_config=LLMConfig(provider="benchmark", model="benchmark-sim"),
            pace_seconds=0.0,
            store=store,
            project_id=scenario_key,
            arxiv_fetcher=_empty_lit,  # type: ignore[arg-type]
            domain_plugin=plugin,
        )
        await session.run_all()

        assert session.phase == PhaseId.COMPLETED
        assert session.report is not None
        assert any(p.verification.status == "VERIFIED" for p in session.proposals), [
            (p.proposal_id, p.verification.status, p.verification.stderr) for p in session.proposals
        ]
        assert session.report.final_verification.status == "VERIFIED", (
            session.report.final_verification.stderr
        )
        assert "DBTL Decision Card" in session.report.report_section_headers.get("part1", "")
    finally:
        store.close()
