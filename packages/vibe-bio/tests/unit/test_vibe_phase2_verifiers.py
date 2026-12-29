"""Unit tests for VIBE Phase 2 Bio Gateway, Pillar 2 KB verifier, and Pillar 3 rigor/safety gate."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from vibe_bio.bio_gateway import (
    BioGatewayCache,
    BioGatewayClient,
    BioGatewayError,
    build_ebna1_offline_fixtures,
    normalize_alphafold_uniprot_id,
)
from vibe_bio.bio_gateway.client import validate_bio_gateway_url
from vibe_bio.router import build_vibe_router
from vibe_bio.schemas import CanonicalBioEntity, ExperimentalValidationPlan
from vibe_bio.verifiers import verify_entities_against_kb, verify_rigor_and_safety
from vibe_bio.verifiers.bio_kb_verifier import extract_canonical_entities_from_text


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
    assert validate_bio_gateway_url("https://alphafold.ebi.ac.uk/api/prediction/P04637") == "alphafold.ebi.ac.uk"


@pytest.mark.unit
def test_normalize_alphafold_uniprot_id() -> None:
    assert normalize_alphafold_uniprot_id("P04637") == "P04637"
    assert normalize_alphafold_uniprot_id("af-p04637-f1") == "P04637"
    assert normalize_alphafold_uniprot_id("AF-P04637-2-F1") == "P04637-2"
    assert normalize_alphafold_uniprot_id("AF-P01116-F1-model_v4") == "P01116"
    assert normalize_alphafold_uniprot_id("   ") == ""


@pytest.mark.unit
async def test_bio_gateway_alphafold_offline_and_live_parsing(monkeypatch: pytest.MonkeyPatch) -> None:
    gw = _make_offline_gateway()
    by_uniprot = await gw.get_alphafold_entry("P01116")
    by_afdb_id = await gw.get_alphafold_entry("AF-P01116-F1")
    assert by_uniprot is not None
    assert by_afdb_id is not None
    assert by_uniprot["accession"] == "AF-P01116-F1"
    assert by_afdb_id["uniprot_accession"] == "P01116"
    assert by_uniprot["global_plddt"] == pytest.approx(92.4)

    # Live parsing with isoform fallback and >2700 aa fragment detection
    live_gw = BioGatewayClient(cache=BioGatewayCache(":memory:"), allow_network=True)

    async def _fake_fetch_json(url: str, *, headers: dict[str, str] | None = None) -> dict[str, object]:
        del headers
        assert url == "https://alphafold.ebi.ac.uk/api/prediction/P11532"
        return {
            "data": [
                {
                    "entryId": "AF-P11532-F1",
                    "uniprotAccession": "P11532-2",
                    "uniprotId": "DMD_HUMAN",
                    "gene": "DMD",
                    "organismScientificName": "Homo sapiens",
                    "taxId": 9606,
                    "uniprotSequence": "MLWWEEVEDCYEREDVQKKT",
                    "uniprotStart": 1,
                    "uniprotEnd": 3685,
                    "globalMetricValue": 78.5,
                    "fractionPlddtVeryLow": 0.08,
                    "fractionPlddtLow": 0.12,
                    "fractionPlddtConfident": 0.30,
                    "fractionPlddtVeryHigh": 0.50,
                    "latestVersion": 4,
                    "cifUrl": "https://alphafold.ebi.ac.uk/files/AF-P11532-F1-model_v4.cif",
                    "paeDocUrl": "https://alphafold.ebi.ac.uk/files/AF-P11532-F1-predicted_aligned_error_v4.json",
                }
            ]
        }

    monkeypatch.setattr(live_gw, "_fetch_json_bounded", _fake_fetch_json)
    parsed = await live_gw.get_entity_record("AlphaFold", "AF-P11532-F1")
    assert parsed is not None
    assert parsed["accession"] == "AF-P11532-F1"
    assert parsed["is_isoform_fallback"] is True
    assert parsed["is_fragment"] is True
    assert parsed["is_fixture"] is False
    assert parsed["kb_provenance"] == "LIVE_KB"
    # Second call served from SQLite cache without invoking network again
    cached = await live_gw.get_alphafold_entry("P11532")
    assert cached is not None
    assert cached["kb_provenance"] == "CACHED_KB"
    assert {k: v for k, v in cached.items() if k != "kb_provenance"} == {
        k: v for k, v in parsed.items() if k != "kb_provenance"
    }


@pytest.mark.unit
def test_extract_canonical_entities_recognizes_alphafold_and_afdb() -> None:
    extracted = extract_canonical_entities_from_text(
        "Compare AlphaFold:P04637 with AFDB:AF-P01116-F1, AlphaFold:A0A024RBG1-2-F12-model_v4, and PDB:6OIM."
    )
    pairs = [(e.registry, e.accession) for e in extracted]
    assert ("AlphaFold", "P04637") in pairs
    assert ("AlphaFold", "AF-P01116-F1") in pairs
    assert ("AlphaFold", "A0A024RBG1-2-F12-model_v4") in pairs
    assert ("PDB", "6OIM") in pairs


@pytest.mark.unit
async def test_bio_gateway_alphafold_fragments_and_defensive_coercion(monkeypatch: pytest.MonkeyPatch) -> None:
    live_gw = BioGatewayClient(cache=BioGatewayCache(":memory:"), allow_network=True)
    fetch_calls = 0

    async def _fake_fetch_json(url: str, *, headers: dict[str, str] | None = None) -> dict[str, object]:
        nonlocal fetch_calls
        del headers
        fetch_calls += 1
        assert url == "https://alphafold.ebi.ac.uk/api/prediction/Q8WZ42"
        return {
            "data": [
                {
                    "entryId": "AF-Q8WZ42-F1",
                    "uniprotAccession": "Q8WZ42",
                    "uniprotSequence": "MTTQAPTFTQ",
                    "uniprotStart": 1,
                    "uniprotEnd": 10,
                    "taxId": 9606,
                    "globalMetricValue": 85.0,
                    "fractionPlddtVeryLow": 0.05,
                },
                {
                    "entryId": "AF-Q8WZ42-F2",
                    "uniprotAccession": "Q8WZ42",
                    "uniprotSequence": "MKACDEFGH",
                    "uniprotStart": 201,
                    "uniprotEnd": 209,
                    "taxId": "9606",
                    "globalMetricValue": "not-a-number",
                    "fractionPlddtVeryLow": None,
                    "latestVersion": True,
                },
            ]
        }

    monkeypatch.setattr(live_gw, "_fetch_json_bounded", _fake_fetch_json)
    f1 = await live_gw.get_alphafold_entry("Q8WZ42")
    assert f1 is not None
    assert f1["accession"] == "AF-Q8WZ42-F1"
    assert f1["is_fragment"] is True

    # Requesting F2 must NOT return cached F1, and must parse malformed numeric fields safely.
    f2 = await live_gw.get_alphafold_entry("AF-Q8WZ42-F2")
    assert f2 is not None
    assert f2["accession"] == "AF-Q8WZ42-F2"
    assert f2["sequence_start"] == 201
    assert f2["global_plddt"] == 0.0
    assert f2["latest_version"] == 0

    # Cached F1 must still be returned for bare UniProt ID (F2 did not overwrite it).
    f1_again = await live_gw.get_alphafold_entry("Q8WZ42")
    assert f1_again is not None
    assert f1_again["accession"] == "AF-Q8WZ42-F1"

    # Nonexistent explicit fragment returns None rather than aliasing F1.
    assert await live_gw.get_alphafold_entry("AF-Q8WZ42-F99") is None
    assert fetch_calls == 3

    # Fragment mutation check uses sequence_start=201 offset (pos 203 is 'A', pos 1 is out of range).
    res_ok = await verify_entities_against_kb(
        [
            CanonicalBioEntity(
                entity_type="protein",
                symbol_or_name="Titin F2",
                registry="AlphaFold",
                accession="AF-Q8WZ42-F2",
                mutations=["A203G"],
            )
        ],
        live_gw,
        expected_taxid=9606,
    )
    assert res_ok.status == "WARNING"  # fragment warning, no mutation error
    assert "ref residue confirmed (A)" in res_ok.stdout

    res_oob = await verify_entities_against_kb(
        [
            CanonicalBioEntity(
                entity_type="protein",
                symbol_or_name="Titin F2",
                registry="AlphaFold",
                accession="AF-Q8WZ42-F2",
                mutations=["M1V"],
            )
        ],
        live_gw,
        expected_taxid=9606,
    )
    assert res_oob.status == "FAILED"
    assert "span=201..209" in res_oob.stderr


@pytest.mark.unit
async def test_pillar2_verifies_alphafold_mutations_and_warns_on_disorder() -> None:
    gw = _make_offline_gateway()
    ordered_entities = [
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="KRAS",
            registry="AlphaFold",
            accession="AF-P01116-F1",
            mutations=["G12C"],
        )
    ]
    res_ok = await verify_entities_against_kb(ordered_entities, gw, expected_taxid=9606)
    assert res_ok.status == "VERIFIED", res_ok.stderr
    assert "ref residue confirmed (G)" in res_ok.stdout
    assert "global pLDDT=92.4" in res_ok.stdout

    disordered_entities = [
        CanonicalBioEntity(
            entity_type="protein",
            symbol_or_name="EBNA1",
            registry="AlphaFold",
            accession="P03211",
        )
    ]
    res_warn = await verify_entities_against_kb(disordered_entities, gw, expected_taxid=9606)
    assert res_warn.status == "WARNING"
    assert "intrinsically disordered" in res_warn.stderr


@pytest.mark.unit
def test_vibe_router_alphafold_lookup_endpoint() -> None:
    app = FastAPI()
    app.include_router(
        build_vibe_router(
            get_store=lambda: None,
            require_admin=lambda _p: None,
            require_api_access=lambda: {"sub": "tester"},
        )
    )
    client = TestClient(app)
    resp = client.get("/api/vibe/alphafold/AF-P04637-F1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["entry"]["uniprot_accession"] == "P04637"
    assert body["entry"]["global_plddt"] == pytest.approx(73.1)

    missing = client.get("/api/vibe/alphafold/P99999")
    assert missing.status_code == 404


@pytest.mark.unit
def test_vibe_router_alphafold_hides_raw_upstream_error_detail(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(self: BioGatewayClient, accession: str) -> dict[str, object] | None:
        del self, accession
        raise BioGatewayError("internal-dns-ip-10.0.0.5")

    monkeypatch.setattr(BioGatewayClient, "get_alphafold_entry", _boom)
    app = FastAPI()
    app.include_router(
        build_vibe_router(
            get_store=lambda: None,
            require_admin=lambda _p: None,
            require_api_access=lambda: {"sub": "tester"},
        )
    )
    client = TestClient(app)
    resp = client.get("/api/vibe/alphafold/P04637")
    assert resp.status_code == 502
    assert resp.json()["detail"] == "AlphaFold DB lookup failed."
    assert "10.0.0.5" not in resp.text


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
