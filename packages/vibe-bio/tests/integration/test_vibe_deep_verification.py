"""Tests for VIBE parameter sensitivity (FRAGILE_TO_UNKNOWNS), RDKit SMILES/PAINS, contradictions, and Europe PMC XML."""

from __future__ import annotations

import pytest
from agentic_science_core.schemas import LiteratureReference
from vibe_bio.bio_gateway import BioGatewayClient, build_ebna1_offline_fixtures
from vibe_bio.literature import (
    extract_bio_reference_source,
    format_bio_literature_grounding,
    parse_europepmc_fulltext_xml,
)
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan
from vibe_bio.verifiers import (
    analyze_parameter_sensitivity_async,
    detect_literature_contradictions,
    run_bio_verification_suite_async,
    validate_smiles_with_rdkit,
    verify_entities_against_kb,
)


@pytest.mark.integration
async def test_parameter_sensitivity_flags_fragile_vs_robust_models() -> None:
    fragile_code = (
        "k_on = 2.0\n"
        "k_off = 1.0\n"
        "RESULT_METRIC = k_on / k_off\n"
        "assert RESULT_METRIC > 1.0\n"
    )
    fragile_report = await analyze_parameter_sensitivity_async(
        fragile_code, multipliers=(0.2, 5.0), timeout_seconds=10.0
    )
    assert fragile_report.fragile_to_unknowns is True
    assert fragile_report.trust_tier == "FRAGILE_TO_UNKNOWNS"
    assert "k_on" in fragile_report.fragile_parameters
    assert "k_off" in fragile_report.fragile_parameters

    robust_code = (
        "baseline_ratio = 50.0\n"
        "RESULT_METRIC = baseline_ratio\n"
        "assert RESULT_METRIC > 1.0\n"
    )
    robust_report = await analyze_parameter_sensitivity_async(
        robust_code, multipliers=(0.2, 5.0), timeout_seconds=10.0
    )
    assert robust_report.fragile_to_unknowns is False
    assert robust_report.trust_tier == "UNCERTAINTY_QUANTIFIED"
    assert robust_report.fragile_parameters == []


@pytest.mark.integration
async def test_smiles_validation_and_pains_in_bio_kb_verifier() -> None:
    ok_aspirin, canon, _alerts = validate_smiles_with_rdkit("CC(=O)Oc1ccccc1C(=O)O")
    assert ok_aspirin is True
    assert canon

    ok_bad, err_msg, _ = validate_smiles_with_rdkit("C1(CC")
    assert ok_bad is False
    assert "Invalid SMILES" in err_msg

    gw = BioGatewayClient(offline_fixtures=build_ebna1_offline_fixtures(), allow_network=False)
    bad_mol = CanonicalBioEntity(
        entity_type="small_molecule",
        symbol_or_name="BrokenLigand",
        registry="PubChem",
        accession="99999999",
        smiles="C1(CC",
    )
    res_bad = await verify_entities_against_kb([bad_mol], gw)
    assert res_bad.status == "FAILED"
    assert "SMILES validation failed" in res_bad.stderr

    good_mol = CanonicalBioEntity(
        entity_type="small_molecule",
        symbol_or_name="Aspirin",
        registry="PubChem",
        accession="2244",
        smiles="CC(=O)Oc1ccccc1C(=O)O",
    )
    res_good = await verify_entities_against_kb([good_mol], gw)
    assert res_good.status in ("VERIFIED", "WARNING")
    assert "canonical SMILES validated" in res_good.stdout


@pytest.mark.integration
async def test_cross_paper_contradiction_detection_and_suite_integration() -> None:
    paper_a = LiteratureReference(
        arxiv_id="PMID:11111111",
        title="EBNA1 activates MYC transcription and is essential for Burkitt lymphoma survival",
        authors=["Author A"],
        published="2023",
        primary_category="bio:MED",
        summary="EBNA1 promotes survival and increases viability across EBV+ lines.",
        url="https://pubmed.ncbi.nlm.nih.gov/11111111/",
    )
    paper_b = LiteratureReference(
        arxiv_id="PMID:22222222",
        title="EBNA1 is dispensable for proliferation in MYC-overexpressing lymphoma clones",
        authors=["Author B"],
        published="2024",
        primary_category="bio:MED",
        summary="EBNA1 depletion fails to inhibit growth and shows no effect on viability in high-MYC lines.",
        url="https://pubmed.ncbi.nlm.nih.gov/22222222/",
    )
    report = detect_literature_contradictions([paper_a, paper_b])
    assert report.contested is True
    assert report.trust_tier == "CONTESTED_IN_LITERATURE"
    assert any(f.shared_entity == "EBNA1" for f in report.findings)

    plan = ExperimentalValidationPlan(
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
    artifact = await run_bio_verification_suite_async(
        "k_on = 2.0\nk_off = 1.0\nRESULT_METRIC = k_on / k_off\nassert RESULT_METRIC > 1.0\n",
        entities=[
            CanonicalBioEntity(
                entity_type="protein",
                symbol_or_name="EBNA1 (B95-8)",
                registry="UniProt",
                accession="P03211",
            )
        ],
        citations=["PMID:30190596"],
        validation_plan=plan,
        papers=[paper_a, paper_b],
        run_sensitivity_sweep=True,
    )
    assert any(c.prover == "bio_sensitivity" for c in artifact.checks)
    assert any("FRAGILE_TO_UNKNOWNS" in w for w in artifact.verification_warnings)
    assert any("CONTESTED_IN_LITERATURE" in w for w in artifact.verification_warnings)


@pytest.mark.integration
async def test_europepmc_fulltext_xml_extraction_and_xxe_rejection() -> None:
    sample_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <article>
      <front><article-meta>
        <abstract><p>Sotorasib traps KRAS G12C in the GDP-bound conformation.</p></abstract>
      </article-meta></front>
      <body>
        <sec>
          <title>Materials and Methods</title>
          <p>Isogenic KRAS4B (UniProt:P01116, HGNC:6407) cells were treated with sotorasib from 1 nM to 10 uM.</p>
        </sec>
        <sec>
          <title>Results</title>
          <p>Co-inhibition of SHP2 increased covalent engagement 5.2-fold with IC50 = 45 nM (p &lt; 0.001) as seen in PDB:6OIM.</p>
        </sec>
      </body>
    </article>
    """
    parsed = parse_europepmc_fulltext_xml(sample_xml)
    assert "methods" in parsed["sections"]
    assert "results" in parsed["sections"]
    assert any("5.2-fold" in c or "IC50" in c for c in parsed["quantitative_claims"])
    assert "UniProt:P01116" in parsed["extracted_entities"]
    assert "PDB:6OIM" in parsed["extracted_entities"]

    with pytest.raises(ValueError, match="DOCTYPE or ENTITY"):
        parse_europepmc_fulltext_xml("<!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><a/>")

    class _FakeXMLGateway:
        async def _fetch_text_bounded(self, url: str, **_kwargs: object) -> str:
            assert "PMC7654321/fullTextXML" in url
            return sample_xml

    paper = LiteratureReference(
        arxiv_id="PMC7654321",
        title="KRAS G12C Covalent Inhibition Study",
        authors=["Canon J"],
        published="2019",
        primary_category="bio:PMC",
        summary="Abstract without accessions.",
        url="https://europepmc.org/article/PMC/PMC7654321",
        reference_id="PMC7654321",
    )
    ext = await extract_bio_reference_source(paper, gateway=_FakeXMLGateway(), fetch_fulltext=True)  # type: ignore[arg-type]
    assert ext is not None
    assert ext.source == "europepmc_fulltext_xml"
    assert ext.pmcid == "PMC7654321"
    assert "UniProt:P01116" in ext.extracted_entities
    assert "results" in ext.sections
    grounding = format_bio_literature_grounding([ext], "KRAS G12C")
    assert "Methods:" in grounding
    assert "Results:" in grounding
    assert "Quantitative Claims:" in grounding
