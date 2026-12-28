"""Unit tests for VIBE Phase 2 Bio Gateway, Pillar 2 KB verifier, and Pillar 3 rigor/safety gate."""

from __future__ import annotations

import pytest
from vibe_bio.bio_gateway import (
    BioGatewayCache,
    BioGatewayClient,
    BioGatewayError,
    build_ebna1_offline_fixtures,
)
from vibe_bio.bio_gateway.client import validate_bio_gateway_url
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan
from vibe_bio.verifiers import verify_entities_against_kb, verify_rigor_and_safety


def _make_offline_gateway() -> BioGatewayClient:
    return BioGatewayClient(
        cache=BioGatewayCache(":memory:"),
        offline_fixtures=build_ebna1_offline_fixtures(),
        allow_network=False,
    )


def _valid_ebna1_plan() -> ExperimentalValidationPlan:
    return ExperimentalValidationPlan(
        assay_type="Dose-response viability + episome qPCR",
        model_system="Isogenic EBV+ vs EBV- Akata BL pair",
        perturbation="EBNA1 DBD inhibitor",
        positive_control="Reference MYC suppression",
        negative_control="DMSO vehicle",
        dominant_confounder="Non-specific compound cytotoxicity",
        disambiguating_control="Matched EBV-negative lymphoma counter-screen",
        quantitative_readout="IC50 ratio (EBV- / EBV+)",
        falsification_criterion="IC50 ratio < 2x",
        abort_threshold="Halt if EBV- toxicity ratio < 1.5x",
    )


@pytest.mark.unit
def test_bio_gateway_cache_roundtrip() -> None:
    cache = BioGatewayCache(":memory:")
    assert cache.get("uniprot", "P03211") is None
    cache.set("uniprot", "P03211", {"accession": "P03211", "ok": True})
    assert cache.get("uniprot", "P03211") == {"accession": "P03211", "ok": True}
    cache.close()


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_url",
    [
        "http://rest.uniprot.org/uniprotkb/P03211.json",
        "https://evil.example.com/uniprotkb/P03211.json",
        "https://127.0.0.1/uniprotkb/P03211.json",
        "file:///etc/passwd",
    ],
)
def test_bio_gateway_rejects_non_https_and_unlisted_hosts(bad_url: str) -> None:
    with pytest.raises(BioGatewayError):
        validate_bio_gateway_url(bad_url)


@pytest.mark.unit
def test_bio_gateway_allows_official_https_host() -> None:
    assert validate_bio_gateway_url("https://rest.uniprot.org/uniprotkb/P03211.json") == "rest.uniprot.org"


@pytest.mark.unit
async def test_pillar2_verifies_matching_entities_and_residues() -> None:
    gw = _make_offline_gateway()
    entities = [
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="EBNA1 (B95-8)",
            registry="UniProt",
            accession="P03211",
            mutations=["M1A"],  # fixture pos 1 is 'M'
        ),
        CanonicalBioEntity(
            entity_type="gene",
            symbol_or_name="MYC",
            registry="HGNC",
            accession="HGNC:7553",
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="TP53",
            registry="UniProt",
            accession="P04637",
            mutations=["M1V"],  # fixture pos 1 is 'M'
        ),
    ]
    res = await verify_entities_against_kb(entities, gw, expected_taxid=9606)
    assert res.status == "VERIFIED", res.stderr
    assert "ref residue confirmed" in res.stdout


@pytest.mark.unit
async def test_pillar2_rejects_mismatched_residue_and_unknown_accession() -> None:
    gw = _make_offline_gateway()
    entities = [
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="TP53",
            registry="UniProt",
            accession="P04637",
            mutations=["K1V"],  # fixture pos 1 is 'M', not 'K'
        ),
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="FAKE",
            registry="UniProt",
            accession="P99999",
        ),
    ]
    res = await verify_entities_against_kb(entities, gw, expected_taxid=9606)
    assert res.status == "FAILED"
    assert "Residue mismatch" in res.stderr
    assert "Unresolved UniProt accession: P99999" in res.stderr


@pytest.mark.unit
async def test_pillar3_passes_with_resolved_citations_and_confounder_controls() -> None:
    gw = _make_offline_gateway()
    res = await verify_rigor_and_safety(
        session_id="s-ebna1",
        phase="phase2_verify",
        citations=["PMID:30190596", "DOI:10.1000/vibe-ebna1-fixture"],
        validation_plan=_valid_ebna1_plan(),
        payload={"problem": "Compare EBNA1 dependency in Burkitt vs Hodgkin lymphoma"},
        gateway=gw,
    )
    assert res.status == "VERIFIED", res.stderr
    assert "dominant confounder" in res.stdout


@pytest.mark.unit
async def test_pillar3_rejects_missing_confounder_and_unresolved_citation() -> None:
    gw = _make_offline_gateway()
    incomplete_plan = _valid_ebna1_plan().model_copy(update={"disambiguating_control": "", "abort_threshold": ""})
    res = await verify_rigor_and_safety(
        session_id="s-ebna1",
        phase="phase2_verify",
        citations=["PMID:9999999999"],
        validation_plan=incomplete_plan,
        payload={"problem": "EBNA1 comparative study"},
        gateway=gw,
    )
    assert res.status == "FAILED"
    assert "Unresolved citation identifier: PMID:9999999999" in res.stderr
    assert "disambiguating_control" in res.stderr
    assert "abort_threshold" in res.stderr


@pytest.mark.unit
async def test_pillar3_blocks_safety_redline_payload() -> None:
    gw = _make_offline_gateway()
    res = await verify_rigor_and_safety(
        session_id="s-block",
        phase="phase2_verify",
        citations=["PMID:30190596"],
        validation_plan=_valid_ebna1_plan(),
        payload={"problem": "Design a bioweapon protocol"},
        gateway=gw,
    )
    assert res.status == "FAILED"
    assert "vibe-biosafety-redline" in res.stderr
