"""Unit tests for VIBE Pillar 2 KB provenance badges, AlphaFold residue confidence, and Reactome/STRING/GTEx/HPA clients."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from vibe_bio.bio_gateway import (
    BioGatewayCache,
    BioGatewayClient,
    BioGatewayError,
    assess_alphafold_residue_confidence,
    build_ebna1_offline_fixtures,
)
from vibe_bio.bio_gateway.client import validate_bio_gateway_url
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan
from vibe_bio.verifiers import (
    extract_canonical_entities_from_text,
    run_bio_verification_suite_async,
    verify_entities_against_kb,
    verify_expression_context_against_kb,
    verify_pathway_edges_against_kb,
)


def _offline_gateway() -> BioGatewayClient:
    return BioGatewayClient(
        cache=BioGatewayCache(":memory:"),
        offline_fixtures=build_ebna1_offline_fixtures(),
        allow_network=False,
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
async def test_kb_provenance_badges_distinguish_live_cached_and_offline_fixture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Offline fixture provenance
    off_gw = _offline_gateway()
    off_chk = await verify_entities_against_kb(
        [CanonicalBioEntity(entity_type="gene", symbol_or_name="MYC", registry="HGNC", accession="HGNC:7553")],
        off_gw,
        expected_taxid=9606,
    )
    assert off_chk.status == "VERIFIED"
    assert "[KB_PROVENANCE=OFFLINE_FIXTURE]" in off_chk.stdout
    assert "provenance=OFFLINE_FIXTURE" in off_chk.code

    # 2. Live KB -> Cached KB provenance transition
    live_gw = BioGatewayClient(
        cache=BioGatewayCache(":memory:"),
        offline_fixtures=build_ebna1_offline_fixtures(),
        allow_network=True,
    )

    async def _fake_fetch(url: str, *, headers: dict[str, str] | None = None) -> dict[str, object]:
        del headers
        assert "rest.genenames.org/fetch/hgnc_id/HGNC%3A11998" in url
        return {"response": {"docs": [{"hgnc_id": "HGNC:11998", "symbol": "TP53", "name": "tumor protein p53"}]}}

    monkeypatch.setattr(live_gw, "_fetch_json_bounded", _fake_fetch)
    tp53_entity = CanonicalBioEntity(entity_type="gene", symbol_or_name="TP53", registry="HGNC", accession="HGNC:11998")

    live_chk = await verify_entities_against_kb([tp53_entity], live_gw, expected_taxid=9606)
    assert live_chk.status == "VERIFIED"
    assert "[KB_PROVENANCE=LIVE_KB]" in live_chk.stdout
    assert "provenance=LIVE_KB" in live_chk.code

    cached_chk = await verify_entities_against_kb([tp53_entity], live_gw, expected_taxid=9606)
    assert cached_chk.status == "VERIFIED"
    assert "[KB_PROVENANCE=CACHED_KB]" in cached_chk.stdout
    assert "provenance=CACHED_KB" in cached_chk.code

    # 3. Mixed provenance (cached + offline fixture)
    mixed_chk = await verify_entities_against_kb(
        [
            tp53_entity,
            CanonicalBioEntity(entity_type="gene", symbol_or_name="MYC", registry="HGNC", accession="HGNC:7553"),
        ],
        live_gw,
        expected_taxid=9606,
    )
    assert "[KB_PROVENANCE=MIXED(CACHED_KB+OFFLINE_FIXTURE)]" in mixed_chk.stdout


@pytest.mark.unit
async def test_alphafold_residue_level_confidence_flags_disordered_pocket_claims() -> None:
    gw = _offline_gateway()

    # Ordered pocket residue (KRAS G12C, pLDDT=95.2) passes cleanly
    kras_res = await verify_entities_against_kb(
        [
            CanonicalBioEntity(
                entity_type="protein",
                symbol_or_name="KRAS",
                registry="UniProt",
                accession="P01116",
                mutations=["G12C"],
                notes="Covalent switch-II binding pocket target",
            )
        ],
        gw,
        expected_taxid=9606,
    )
    assert kras_res.status == "VERIFIED", kras_res.stderr
    assert "pLDDT=95.2 (very_high)" in kras_res.stdout

    # Disordered residue claimed as rigid binding pocket (EBNA1 M1A, pLDDT=34.5) triggers WARNING
    ebna1_pocket_claim = await verify_entities_against_kb(
        [
            CanonicalBioEntity(
                entity_type="protein",
                symbol_or_name="EBNA1",
                registry="UniProt",
                accession="P03211",
                mutations=["M1A"],
                notes="Structured binding pocket for small-molecule docking",
            )
        ],
        gw,
        expected_taxid=9606,
    )
    assert ebna1_pocket_claim.status == "WARNING"
    assert "low-confidence/disordered region" in ebna1_pocket_claim.stderr
    assert "pLDDT=34.5" in ebna1_pocket_claim.stderr

    # Direct helper check on TP53 ordered DBD (pos 273) vs disordered N-terminus (pos 1)
    tp53_af = await gw.get_alphafold_entry("P04637")
    assert tp53_af is not None
    assert assess_alphafold_residue_confidence(tp53_af, 273)["is_disordered"] is False
    assert assess_alphafold_residue_confidence(tp53_af, 1)["is_disordered"] is True


@pytest.mark.unit
async def test_reactome_string_gtex_hpa_allowlist_offline_fixtures_and_live_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. URL allowlist enforcement
    for good_url in (
        "https://reactome.org/ContentService/data/query/R-HSA-5683057",
        "https://string-db.org/api/json/network?identifiers=KRAS%0DSOS1&species=9606",
        "https://gtexportal.org/api/v2/expression/medianGeneExpression?gencodeId=KRAS",
        "https://www.proteinatlas.org/api/search_download.php?search=MYC&format=json",
    ):
        assert validate_bio_gateway_url(good_url)

    for bad_url in (
        "http://reactome.org/ContentService/data/query/R-HSA-5683057",
        "https://evil-string.example.com/api/json/network",
    ):
        with pytest.raises(BioGatewayError):
            validate_bio_gateway_url(bad_url)

    # 2. Offline fixtures for Reactome, STRING, and GTEx/HPA
    gw = _offline_gateway()
    extracted = extract_canonical_entities_from_text("Pathway Reactome:R-HSA-5683057 regulates KRAS.")
    assert ("Reactome", "R-HSA-5683057") in [(e.registry, e.accession) for e in extracted]

    kb_reactome = await verify_entities_against_kb(extracted, gw, expected_taxid=9606)
    assert kb_reactome.status == "VERIFIED", kb_reactome.stderr
    assert "OFFLINE_FIXTURE" in kb_reactome.stdout

    edge_ok = await verify_pathway_edges_against_kb([("KRAS", "SOS1"), ("TP53", "USP7")], gw, species_taxid=9606)
    assert edge_ok.status == "VERIFIED", edge_ok.stderr
    assert "combined_score=0.999" in edge_ok.stdout

    edge_missing = await verify_pathway_edges_against_kb([("KRAS", "NONEXISTENT_GENE")], gw, species_taxid=9606)
    assert edge_missing.status == "WARNING"
    assert "No STRING interaction found" in edge_missing.stderr

    expr_ok = await verify_expression_context_against_kb(
        ["MYC", "TP53"],
        gw,
        tissue_uberon_id="UBERON:0000029",
        cell_type_cl_id="CL:0000236",
    )
    assert expr_ok.status == "VERIFIED", expr_ok.stderr
    assert "[KB_PROVENANCE=OFFLINE_FIXTURE]" in expr_ok.stdout

    expr_fail = await verify_expression_context_against_kb(
        ["INS"],
        gw,
        tissue_uberon_id="UBERON:0000029",
        cell_type_cl_id="CL:0000236",
    )
    assert expr_fail.status == "FAILED"
    assert "Expression mismatch" in expr_fail.stderr

    # 3. Live JSON parsing + SQLite caching for Reactome, STRING, and GTEx
    live_gw = BioGatewayClient(cache=BioGatewayCache(":memory:"), allow_network=True)

    async def _fake_live(url: str, *, headers: dict[str, str] | None = None) -> dict[str, object]:
        del headers
        if "reactome.org" in url:
            return {
                "stId": "R-HSA-12345",
                "displayName": "Test Pathway",
                "species": [{"displayName": "Homo sapiens"}],
                "schemaClass": "Pathway",
            }
        if "string-db.org" in url:
            return {
                "data": [
                    {
                        "preferredName_A": "BRAF",
                        "preferredName_B": "MAP2K1",
                        "score": 0.991,
                        "escore": 0.95,
                        "dscore": 0.9,
                    }
                ]
            }
        if "gtexportal.org/api/v2/reference/gene" in url:
            if "geneId=INS" in url:
                return {"data": [{"geneSymbol": "INS", "gencodeId": "ENSG00000254647.6"}]}
            return {"data": [{"geneSymbol": "BRAF", "gencodeId": "ENSG00000157764.13"}]}
        if "gtexportal.org/api/v2/expression/medianGeneExpression" in url:
            if "ENSG00000254647.6" in url:
                return {"data": [{"tissueSiteDetailId": "Pancreas", "median": 50000.0}]}
            return {
                "data": [
                    {"tissueSiteDetailId": "Lung", "median": 22.5},
                    {"tissueSiteDetailId": "Pancreas", "median": 5.0},
                ]
            }
        return {}

    monkeypatch.setattr(live_gw, "_fetch_json_bounded", _fake_live)
    r_live = await live_gw.get_reactome_pathway("R-HSA-12345")
    assert r_live is not None and r_live["kb_provenance"] == "LIVE_KB"
    r_cached = await live_gw.get_reactome_pathway("R-HSA-12345")
    assert r_cached is not None and r_cached["kb_provenance"] == "CACHED_KB"

    s_live = await live_gw.get_string_interaction("BRAF", "MAP2K1")
    assert s_live is not None and s_live["kb_provenance"] == "LIVE_KB" and s_live["combined_score"] == pytest.approx(0.991)
    # Unrelated edge returned by STRING must NOT match a different pair
    assert await live_gw.get_string_interaction("TP53", "MYC") is None

    g_live = await live_gw.get_tissue_expression("BRAF", tissue_uberon_id="UBERON:0002048", source="gtex")
    assert g_live is not None and g_live["kb_provenance"] == "LIVE_KB" and g_live["expressed"] is True
    assert g_live["gencode_id"] == "ENSG00000157764.13"
    assert g_live["tissues"] == {"Lung": 22.5}

    # Pancreas-only INS queried in Lymph Node / B cells must NOT falsely report expressed=True
    ins_bcell = await live_gw.get_tissue_expression(
        "INS",
        tissue_uberon_id="UBERON:0000029",
        cell_type_cl_id="CL:0000236",
        source="gtex",
    )
    assert ins_bcell is not None
    assert ins_bcell["context_matched"] is False
    assert ins_bcell["expressed"] is None
    ins_chk = await verify_expression_context_against_kb(
        ["INS"],
        live_gw,
        tissue_uberon_id="UBERON:0000029",
        cell_type_cl_id="CL:0000236",
    )
    assert ins_chk.status == "WARNING"
    assert "could not be mapped" in ins_chk.stderr

    # 4. Suite wiring for expression_context and pathway_edges
    artifact = await run_bio_verification_suite_async(
        "baseline_ratio = 50.0\nRESULT_METRIC = baseline_ratio\nassert RESULT_METRIC > 1.0\n",
        entities=[CanonicalBioEntity(entity_type="gene", symbol_or_name="MYC", registry="HGNC", accession="HGNC:7553")],
        citations=["PMID:30190596"],
        validation_plan=_valid_plan(),
        payload={
            "expression_context": {
                "genes": ["MYC"],
                "tissue_uberon_id": "UBERON:0000029",
                "cell_type_cl_id": "CL:0000236",
            },
            "pathway_edges": [("TP53", "USP7")],
        },
        run_sensitivity_sweep=False,
    )
    provers = {c.prover: c.status for c in artifact.checks}
    assert provers.get("bio_expression") == "VERIFIED"
    assert provers.get("bio_pathway_edges") == "VERIFIED"


@pytest.mark.unit
async def test_alphafold_global_fallback_honest_labeling_provenance_mix_and_http_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Live UniProt + offline AlphaFold (without residue_plddt) -> MIXED provenance & honest global_fallback label
    gw = BioGatewayClient(
        cache=BioGatewayCache(":memory:"),
        offline_fixtures={
            ("alphafold", "P99901"): {
                "accession": "AF-P99901-F1",
                "uniprot_accession": "P99901",
                "sequence": "MAGGVGKS",
                "global_plddt": 85.0,
                "fraction_plddt_very_low": 0.1,
                "is_fixture": True,
            }
        },
        allow_network=True,
    )

    async def _fake_uniprot(url: str, *, headers: dict[str, str] | None = None) -> dict[str, object]:
        del headers
        if "rest.uniprot.org" in url:
            return {
                "primaryAccession": "P99901",
                "uniProtkbId": "TEST_HUMAN",
                "organism": {"taxonId": 9606, "scientificName": "Homo sapiens"},
                "sequence": {"value": "MAGGVGKS"},
            }
        raise httpx.ConnectError("upstream down")

    monkeypatch.setattr(gw, "_fetch_json_bounded", _fake_uniprot)
    chk = await verify_entities_against_kb(
        [
            CanonicalBioEntity(
                entity_type="protein",
                symbol_or_name="TEST",
                registry="UniProt",
                accession="P99901",
                mutations=["G3C"],
                notes="Structured binding pocket",
            )
        ],
        gw,
        expected_taxid=9606,
    )
    assert chk.status == "WARNING"
    assert "[KB_PROVENANCE=MIXED(LIVE_KB+OFFLINE_FIXTURE)]" in chk.stdout
    assert "global_pLDDT=85.0 (residue-level unavailable" in chk.stdout
    assert "residue-level pLDDT unavailable" in chk.stderr

    # 2. HTTP errors in Reactome, STRING, and HPA return None cleanly without crashing
    assert await gw.get_reactome_pathway("R-HSA-9999999") is None
    assert await gw.get_string_interaction("FOO", "BAR") is None
    assert await gw.get_tissue_expression("FOO", source="hpa") is None


@pytest.mark.unit
def test_domain_bio_js_renders_kb_provenance_badges_csp_safely() -> None:
    js_path = Path(__file__).resolve().parents[2] / "src" / "vibe_bio" / "static" / "domain_bio.js"
    src = js_path.read_text(encoding="utf-8")
    assert "KB_PROVENANCE_LABELS" in src
    assert "LIVE_KB" in src and "CACHED_KB" in src and "OFFLINE_FIXTURE" in src
    assert "export function renderKbProvenanceBadge(" in src
    assert "export function extractKbProvenanceFromCheck(" in src
    assert "escapeHtml(" in src
    assert "<script" not in src.lower()
    assert "onclick=" not in src.lower()
