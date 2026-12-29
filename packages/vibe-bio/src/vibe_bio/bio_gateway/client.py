"""SSRF-hardened async read-only HTTP client for public bio knowledge and literature APIs."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import quote, urlparse

import httpx
from agentic_science_core.llm_provider import get_shared_http_client
from agentic_science_core.security import assert_endpoint_resolves_safely

from .cache import BioGatewayCache

KBProvenance = Literal["LIVE_KB", "CACHED_KB", "OFFLINE_FIXTURE"]

ALLOWED_BIO_GATEWAY_HOSTS: frozenset[str] = frozenset(
    {
        "rest.uniprot.org",
        "eutils.ncbi.nlm.nih.gov",
        "www.ebi.ac.uk",
        "alphafold.ebi.ac.uk",
        "pubchem.ncbi.nlm.nih.gov",
        "rest.genenames.org",
        "reactome.org",
        "string-db.org",
        "gtexportal.org",
        "www.proteinatlas.org",
    }
)
MAX_RESPONSE_BYTES: int = 2_000_000
DEFAULT_TIMEOUT_SECONDS: float = 15.0
_AFDB_ENTRY_ID_RE = re.compile(r"^AF-([A-Za-z0-9]+(?:-\d+)?)-F(\d+)(?:-model_v\d+)?$", re.IGNORECASE)

# Curated UBERON tissue & CL cell-type aliases used to filter GTEx tissueSiteDetailId and HPA tissue/cell keys.
_ONTOLOGY_CONTEXT_ALIASES: dict[str, tuple[str, ...]] = {
    "UBERON:0000029": ("lymph_node", "lymph node", "ebv-transformed_lymphocytes", "cells_ebv-transformed_lymphocytes", "spleen"),
    "CL:0000236": ("b-cell", "b_cell", "b cell", "memory b-cell", "naive b-cell", "ebv-transformed_lymphocytes", "cells_ebv-transformed_lymphocytes"),
    "UBERON:0002048": ("lung",),
    "UBERON:0002107": ("liver",),
    "UBERON:0000955": ("brain",),
    "UBERON:0001264": ("pancreas",),
    "UBERON:0000178": ("whole_blood", "whole blood", "blood"),
    "UBERON:0000948": ("heart",),
    "UBERON:0002113": ("kidney",),
    "UBERON:0001155": ("colon",),
    "UBERON:0000310": ("breast",),
}


def _filter_expression_by_context(
    tissues: Mapping[str, float],
    *,
    tissue_uberon_id: str,
    cell_type_cl_id: str,
) -> tuple[dict[str, float], bool]:
    """Filter tissue/cell expression map to entries matching requested UBERON/CL context."""
    requested = [x for x in (tissue_uberon_id.strip().upper(), cell_type_cl_id.strip().upper()) if x]
    if not requested:
        return dict(tissues), True
    aliases: list[str] = []
    for ont_id in requested:
        aliases.extend(_ONTOLOGY_CONTEXT_ALIASES.get(ont_id, ()))
    if not aliases:
        return {}, False
    matched = {
        k: v
        for k, v in tissues.items()
        if any(alias in k.lower() for alias in aliases)
    }
    return matched, bool(matched)


def record_kb_provenance(record: Mapping[str, Any] | None) -> KBProvenance:
    """Return canonical KB provenance tag (`LIVE_KB`, `CACHED_KB`, or `OFFLINE_FIXTURE`) for a gateway record."""
    if not isinstance(record, Mapping):
        return "OFFLINE_FIXTURE"
    raw = str(record.get("kb_provenance", "")).strip().upper()
    if raw in ("LIVE_KB", "CACHED_KB", "OFFLINE_FIXTURE"):
        return raw  # type: ignore[return-value]
    if record.get("is_fixture"):
        return "OFFLINE_FIXTURE"
    return "LIVE_KB"


def assess_alphafold_residue_confidence(
    af_record: Mapping[str, Any],
    position: int,
) -> dict[str, Any]:
    """Assess structural confidence (pLDDT / disordered-region status) at 1-based `position`."""
    raw_res_map = af_record.get("residue_plddt")
    res_plddt: float | None = None
    if isinstance(raw_res_map, Mapping):
        raw_val = raw_res_map.get(str(position))
        if raw_val is None:
            raw_val = raw_res_map.get(position)
        if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
            res_plddt = float(raw_val)

    in_disordered_region = False
    raw_regions = af_record.get("disordered_regions")
    if isinstance(raw_regions, (list, tuple)):
        for span in raw_regions:
            if (
                isinstance(span, (list, tuple))
                and len(span) == 2
                and isinstance(span[0], int)
                and isinstance(span[1], int)
                and span[0] <= position <= span[1]
            ):
                in_disordered_region = True
                break

    global_plddt = _safe_float(af_record.get("global_plddt"), 0.0)
    frac_vlow = _safe_float(af_record.get("fraction_plddt_very_low"), 0.0)

    source: Literal["residue", "disordered_region", "global_fallback"]
    if res_plddt is not None:
        score: float | None = res_plddt
        source = "residue"
    elif in_disordered_region:
        score = 40.0
        source = "disordered_region"
    elif global_plddt > 0.0:
        score = global_plddt
        source = "global_fallback"
    else:
        score = None
        source = "global_fallback"

    if in_disordered_region or (score is not None and score < 50.0) or (source == "global_fallback" and frac_vlow >= 0.5):
        band = "very_low_disordered"
        is_disordered = True
    elif score is not None and score < 70.0:
        band = "low"
        is_disordered = False
    elif score is not None and score < 90.0:
        band = "confident"
        is_disordered = False
    elif score is not None:
        band = "very_high"
        is_disordered = False
    else:
        band = "unknown"
        is_disordered = False

    return {
        "position": position,
        "plddt": round(score, 1) if score is not None else None,
        "source": source,
        "confidence_band": band,
        "is_disordered": is_disordered,
        "in_disordered_region": in_disordered_region,
    }


def _safe_int(value: Any, default: int = 0) -> int:
    """Coerce an upstream JSON value to int without raising on unexpected types."""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return default
        try:
            return int(stripped)
        except ValueError:
            try:
                return int(float(stripped))
            except ValueError:
                return default
    return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    """Coerce an upstream JSON value to float without raising on unexpected types."""
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return default
        try:
            return float(stripped)
        except ValueError:
            return default
    return default


def _parse_alphafold_accession(accession: str) -> tuple[str, str | None, int | None]:
    """Parse an AFDB or UniProt accession into (uniprot_id, canonical_entry_id, fragment_num)."""
    cleaned = accession.strip()
    if not cleaned:
        return "", None, None
    match = _AFDB_ENTRY_ID_RE.match(cleaned)
    if match is not None:
        uniprot_id = match.group(1).upper()
        frag_num = int(match.group(2))
        return uniprot_id, f"AF-{uniprot_id}-F{frag_num}", frag_num
    return cleaned.upper(), None, None


def normalize_alphafold_uniprot_id(accession: str) -> str:
    """Normalize either a raw UniProt ID ('P04637') or AFDB entry ID ('AF-P04637-2-F1') to a UniProt ID."""
    uniprot_id, _, _ = _parse_alphafold_accession(accession)
    return uniprot_id


class BioGatewayError(RuntimeError):
    """Raised when a Bio Gateway URL fails host/SSRF checks or exceeds response limits."""


def validate_bio_gateway_url(url: str) -> str:
    """Enforce HTTPS and exact host allowlist before any outbound bio gateway request."""
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        raise BioGatewayError(f"Bio Gateway requires https:// URLs, got scheme {parsed.scheme!r}.")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_BIO_GATEWAY_HOSTS:
        raise BioGatewayError(f"Host {host!r} is not in ALLOWED_BIO_GATEWAY_HOSTS.")
    return host


class BioGatewayClient:
    """Read-only, cached, SSRF-hardened bio knowledge client with optional offline fixtures."""

    def __init__(
        self,
        *,
        cache: BioGatewayCache | None = None,
        offline_fixtures: Mapping[tuple[str, str], dict[str, Any]] | None = None,
        allow_network: bool = False,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._cache = cache if cache is not None else BioGatewayCache()
        self._fixtures: dict[tuple[str, str], dict[str, Any]] = {
            (ns.strip().lower(), ident.strip().lower()): dict(val)
            for (ns, ident), val in (offline_fixtures or {}).items()
        }
        self._allow_network = allow_network
        self._timeout = max(2.0, min(60.0, float(timeout_seconds)))

    async def _fetch_text_bounded(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ) -> str:
        validate_bio_gateway_url(url)
        pinned_ips = await assert_endpoint_resolves_safely("vibe_bio_gateway", url)
        client = get_shared_http_client()
        req_kwargs: dict[str, Any] = {
            "headers": headers or {},
            "timeout": self._timeout,
            "follow_redirects": False,
        }
        if pinned_ips and isinstance(client, httpx.AsyncClient):
            req_kwargs["extensions"] = {"vpi_pinned_ip": pinned_ips[0]}
        async with client.stream("GET", url, **req_kwargs) as response:
            response.raise_for_status()
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > max_bytes:
                    raise BioGatewayError(f"Bio Gateway response exceeded {max_bytes} bytes.")
                chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")

    async def _fetch_json_bounded(self, url: str, *, headers: dict[str, str] | None = None) -> dict[str, Any]:
        raw_text = await self._fetch_text_bounded(url, headers=headers)
        parsed = json.loads(raw_text)
        return parsed if isinstance(parsed, dict) else {"data": parsed}

    def _lookup_local(self, namespace: str, identifier: str) -> dict[str, Any] | None:
        cached = self._cache.get(namespace, identifier)
        if cached is not None:
            out = dict(cached)
            out["kb_provenance"] = "OFFLINE_FIXTURE" if out.get("is_fixture") else "CACHED_KB"
            return out
        fixture = self._fixtures.get((namespace.strip().lower(), identifier.strip().lower()))
        if fixture is not None:
            out = dict(fixture)
            out["is_fixture"] = True
            out["kb_provenance"] = "OFFLINE_FIXTURE"
            return out
        return None

    def _cache_and_tag_live(self, namespace: str, identifier: str, entry: dict[str, Any]) -> dict[str, Any]:
        to_store = dict(entry)
        to_store["is_fixture"] = False
        to_store.pop("kb_provenance", None)
        self._cache.set(namespace, identifier, to_store)
        live = dict(to_store)
        live["kb_provenance"] = "LIVE_KB"
        return live

    async def get_uniprot_entry(self, accession: str) -> dict[str, Any] | None:
        acc = accession.strip()
        if not acc:
            return None
        local = self._lookup_local("uniprot", acc)
        if local is not None:
            return local
        if not self._allow_network:
            return None
        url = f"https://rest.uniprot.org/uniprotkb/{quote(acc, safe='')}.json"
        raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
        seq_obj = raw.get("sequence") or {}
        org_obj = raw.get("organism") or {}
        entry = {
            "accession": str(raw.get("primaryAccession", acc)),
            "entry_name": str(raw.get("uniProtkbId", "")),
            "ncbi_taxid": int(org_obj.get("taxonId", 0)) if org_obj.get("taxonId") is not None else 0,
            "organism": str(org_obj.get("scientificName", "")),
            "sequence": str(seq_obj.get("value", "")),
        }
        return self._cache_and_tag_live("uniprot", acc, entry)

    async def get_hgnc_entry(self, accession: str) -> dict[str, Any] | None:
        acc = accession.strip()
        if not acc:
            return None
        norm_acc = acc if acc.upper().startswith("HGNC:") else f"HGNC:{acc}"
        local = self._lookup_local("hgnc", norm_acc) or self._lookup_local("hgnc", acc)
        if local is not None:
            return local
        if not self._allow_network:
            return None
        url = f"https://rest.genenames.org/fetch/hgnc_id/{quote(norm_acc, safe='')}"
        raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
        docs = ((raw.get("response") or {}).get("docs")) or []
        if not docs or not isinstance(docs[0], dict):
            return None
        doc = docs[0]
        entry = {
            "accession": str(doc.get("hgnc_id", norm_acc)),
            "symbol": str(doc.get("symbol", "")),
            "name": str(doc.get("name", "")),
            "ncbi_taxid": 9606,
        }
        return self._cache_and_tag_live("hgnc", norm_acc, entry)

    async def get_ncbi_tax_entry(self, taxid: str) -> dict[str, Any] | None:
        tid = taxid.strip()
        if not tid:
            return None
        local = self._lookup_local("ncbi_tax", tid)
        if local is not None:
            return local
        if not self._allow_network or not tid.isdigit():
            return None
        url = (
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
            f"?db=taxonomy&id={quote(tid, safe='')}&retmode=json"
        )
        raw = await self._fetch_json_bounded(url)
        rec = (raw.get("result") or {}).get(tid)
        if not isinstance(rec, dict) or rec.get("error"):
            return None
        entry = {
            "accession": tid,
            "scientific_name": str(rec.get("scientificname", "")),
        }
        return self._cache_and_tag_live("ncbi_tax", tid, entry)

    async def get_pdb_entry(self, pdb_id: str) -> dict[str, Any] | None:
        pid = pdb_id.strip().lower()
        if not pid:
            return None
        local = self._lookup_local("pdb", pid)
        if local is not None:
            return local
        if not self._allow_network:
            return None
        url = f"https://www.ebi.ac.uk/pdbe/api/pdb/entry/summary/{quote(pid, safe='')}"
        raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
        items = raw.get(pid)
        if not isinstance(items, list) or not items or not isinstance(items[0], dict):
            return None
        entry = {
            "accession": pid.upper(),
            "title": str(items[0].get("title", "")),
        }
        return self._cache_and_tag_live("pdb", pid, entry)

    async def get_alphafold_entry(self, accession: str) -> dict[str, Any] | None:
        raw_acc = accession.strip()
        if not raw_acc:
            return None
        uniprot_id, canonical_entry_id, fragment_num = _parse_alphafold_accession(raw_acc)
        if not uniprot_id:
            return None
        local = self._lookup_local("alphafold", raw_acc)
        if local is None and canonical_entry_id is not None:
            local = self._lookup_local("alphafold", canonical_entry_id)
        if local is None and (fragment_num is None or fragment_num == 1):
            local = self._lookup_local("alphafold", uniprot_id)
        if local is not None:
            return local
        if not self._allow_network:
            return None
        url = f"https://alphafold.ebi.ac.uk/api/prediction/{quote(uniprot_id, safe='')}"
        raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
        raw_data = raw.get("data")
        raw_entries: list[Any] = raw_data if isinstance(raw_data, list) else ([raw] if raw else [])
        entries = [item for item in raw_entries if isinstance(item, dict)]
        if not entries:
            return None

        chosen: dict[str, Any] | None = None
        if canonical_entry_id is not None:
            chosen = next(
                (e for e in entries if str(e.get("entryId", "")).upper() == canonical_entry_id),
                None,
            )
            if chosen is None:
                return None
        else:
            exact_matches = [e for e in entries if str(e.get("uniprotAccession", "")).upper() == uniprot_id]
            if exact_matches:
                chosen = next(
                    (e for e in exact_matches if str(e.get("entryId", "")).upper().endswith("-F1")),
                    exact_matches[0],
                )
            else:
                chosen = max(
                    entries,
                    key=lambda e: _safe_int(e.get("uniprotEnd") or e.get("sequenceEnd"), 0),
                )

        chosen_uniprot = str(chosen.get("uniprotAccession", "")).strip()
        is_isoform_fallback = bool(chosen_uniprot) and chosen_uniprot.upper() != uniprot_id

        max_seq_len = max(
            (_safe_int(e.get("uniprotEnd") or e.get("sequenceEnd"), 0) for e in entries),
            default=0,
        )
        sequence = str(chosen.get("uniprotSequence", ""))
        seq_end = _safe_int(chosen.get("uniprotEnd") or chosen.get("sequenceEnd"), len(sequence))
        seq_start = _safe_int(
            chosen.get("uniprotStart") or chosen.get("sequenceStart"),
            1 if sequence else 0,
        )
        taxid = _safe_int(chosen.get("taxId"), 0)
        latest_version = _safe_int(chosen.get("latestVersion"), 0)
        entry_id = str(chosen.get("entryId") or canonical_entry_id or f"AF-{uniprot_id}-F1")

        entry = {
            "accession": entry_id,
            "uniprot_accession": chosen_uniprot or uniprot_id,
            "entry_name": str(chosen.get("uniprotId", "")),
            "gene": str(chosen.get("gene", "")),
            "organism": str(chosen.get("organismScientificName", "")),
            "ncbi_taxid": taxid,
            "sequence": sequence,
            "sequence_start": seq_start,
            "sequence_end": seq_end,
            "global_plddt": _safe_float(chosen.get("globalMetricValue"), 0.0),
            "fraction_plddt_very_low": _safe_float(chosen.get("fractionPlddtVeryLow"), 0.0),
            "fraction_plddt_low": _safe_float(chosen.get("fractionPlddtLow"), 0.0),
            "fraction_plddt_confident": _safe_float(chosen.get("fractionPlddtConfident"), 0.0),
            "fraction_plddt_very_high": _safe_float(chosen.get("fractionPlddtVeryHigh"), 0.0),
            "latest_version": latest_version,
            "cif_url": str(chosen.get("cifUrl", "")),
            "pae_doc_url": str(chosen.get("paeDocUrl", "")),
            "is_isoform_fallback": is_isoform_fallback,
            "is_fragment": max_seq_len > 2700 or len(entries) > 1,
        }
        live = self._cache_and_tag_live("alphafold", entry_id, entry)
        if fragment_num is None or fragment_num == 1:
            self._cache.set("alphafold", uniprot_id, {**entry, "is_fixture": False})
        if raw_acc.lower() not in {entry_id.lower(), uniprot_id.lower()}:
            self._cache.set("alphafold", raw_acc, {**entry, "is_fixture": False})
        return live

    async def get_pubchem_entry(self, cid: str) -> dict[str, Any] | None:
        clean = cid.strip()
        if not clean:
            return None
        local = self._lookup_local("pubchem", clean)
        if local is not None:
            return local
        if not self._allow_network or not clean.isdigit():
            return None
        url = (
            f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{quote(clean, safe='')}"
            "/property/MolecularFormula,CanonicalSMILES/JSON"
        )
        raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
        props = ((raw.get("PropertyTable") or {}).get("Properties")) or []
        if not props or not isinstance(props[0], dict):
            return None
        entry = {
            "accession": clean,
            "formula": str(props[0].get("MolecularFormula", "")),
            "smiles": str(props[0].get("CanonicalSMILES", "")),
        }
        return self._cache_and_tag_live("pubchem", clean, entry)

    async def get_reactome_pathway(self, pathway_id: str) -> dict[str, Any] | None:
        """Fetch read-only Reactome pathway metadata (cached, SSRF-hardened, offline-fixture supported)."""
        pid = pathway_id.strip().upper()
        if not pid:
            return None
        local = self._lookup_local("reactome", pid)
        if local is not None:
            return local
        if not self._allow_network:
            return None
        url = f"https://reactome.org/ContentService/data/query/{quote(pid, safe='')}"
        try:
            raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
        except (BioGatewayError, httpx.HTTPError, ValueError):
            return None
        if not raw or not (raw.get("stId") or raw.get("displayName")):
            return None
        species_list = raw.get("species") or []
        species_name = (
            str(species_list[0].get("displayName", ""))
            if isinstance(species_list, list) and species_list and isinstance(species_list[0], dict)
            else str(raw.get("speciesName", ""))
        )
        entry = {
            "accession": str(raw.get("stId", pid)),
            "display_name": str(raw.get("displayName", "")),
            "species": species_name,
            "schema_class": str(raw.get("schemaClass", "")),
            "ncbi_taxid": 9606 if "homo sapiens" in species_name.lower() else 0,
        }
        return self._cache_and_tag_live("reactome", pid, entry)

    async def get_string_interaction(
        self,
        protein_a: str,
        protein_b: str,
        *,
        species_taxid: int = 9606,
    ) -> dict[str, Any] | None:
        """Query STRING for a protein-protein interaction edge between `protein_a` and `protein_b`."""
        a = protein_a.strip().upper()
        b = protein_b.strip().upper()
        if not a or not b:
            return None
        pair_key = "|".join(sorted((a, b)))
        cache_key = f"{species_taxid}:{pair_key}"
        local = self._lookup_local("string", cache_key) or self._lookup_local("string", pair_key)
        if local is not None:
            return local
        if not self._allow_network:
            return None
        identifiers = quote(f"{a}\r{b}", safe="")
        url = (
            "https://string-db.org/api/json/network"
            f"?identifiers={identifiers}&species={int(species_taxid)}&caller_identity=vibe_bio"
        )
        try:
            raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
        except (BioGatewayError, httpx.HTTPError, ValueError):
            return None
        raw_edges = raw.get("data")
        edges: list[Any] = raw_edges if isinstance(raw_edges, list) else []
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            pa = str(edge.get("preferredName_A", "")).strip().upper()
            pb = str(edge.get("preferredName_B", "")).strip().upper()
            sid_a = str(edge.get("stringId_A", "")).strip().upper()
            sid_b = str(edge.get("stringId_B", "")).strip().upper()
            matched_pref = {pa, pb} == {a, b}
            matched_sid = {sid_a, sid_b} == {a, b}
            if matched_pref or matched_sid:
                score = _safe_float(edge.get("score"), 0.0)
                entry = {
                    "protein_a": pa or a,
                    "protein_b": pb or b,
                    "species_taxid": int(species_taxid),
                    "combined_score": round(score, 4),
                    "experimental_score": round(_safe_float(edge.get("escore"), 0.0), 4),
                    "database_score": round(_safe_float(edge.get("dscore"), 0.0), 4),
                }
                return self._cache_and_tag_live("string", cache_key, entry)
        return None

    async def _resolve_gtex_gencode_id(self, gene: str) -> str | None:
        """Resolve a HGNC gene symbol to a versioned GTEx GENCODE ID (cached)."""
        if gene.startswith("ENSG"):
            return gene
        local = self._lookup_local("gtex_gene", gene)
        if local is not None and local.get("gencode_id"):
            return str(local["gencode_id"])
        url = (
            "https://gtexportal.org/api/v2/reference/gene"
            f"?geneId={quote(gene, safe='')}&gencodeVersion=v26&genomeBuild=GRCh38%2Fhg38"
        )
        try:
            raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
        except (BioGatewayError, httpx.HTTPError, ValueError):
            return None
        raw_rows = raw.get("data")
        rows: list[Any] = raw_rows if isinstance(raw_rows, list) else []
        for row in rows:
            if not isinstance(row, dict):
                continue
            gid = str(row.get("gencodeId", "")).strip()
            sym = str(row.get("geneSymbol", "")).strip().upper()
            if gid and (sym == gene or len(rows) == 1):
                self._cache_and_tag_live("gtex_gene", gene, {"gene": gene, "gencode_id": gid})
                return gid
        return None

    async def get_tissue_expression(
        self,
        gene_symbol: str,
        *,
        tissue_uberon_id: str = "",
        cell_type_cl_id: str = "",
        source: Literal["auto", "gtex", "hpa"] = "auto",
    ) -> dict[str, Any] | None:
        """Query GTEx / Human Protein Atlas (HPA) for gene expression in a tissue or cell-type context."""
        gene = gene_symbol.strip().upper()
        if not gene:
            return None
        tissue_norm = tissue_uberon_id.strip().upper()
        cell_norm = cell_type_cl_id.strip().upper()
        context_key = f"{gene}|{tissue_norm}|{cell_norm}"

        local = (
            self._lookup_local("expression", context_key)
            or (self._lookup_local("expression", f"{gene}|{tissue_norm}") if tissue_norm else None)
            or self._lookup_local("expression", gene)
        )
        if local is not None:
            return local
        if not self._allow_network:
            return None

        if source in ("auto", "gtex"):
            gencode_id = await self._resolve_gtex_gencode_id(gene)
            if gencode_id:
                url = (
                    "https://gtexportal.org/api/v2/expression/medianGeneExpression"
                    f"?gencodeId={quote(gencode_id, safe='')}&datasetId=gtex_v8"
                )
                try:
                    raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
                    raw_gtex = raw.get("data")
                    rows: list[Any] = raw_gtex if isinstance(raw_gtex, list) else []
                    if rows:
                        all_tissues: dict[str, float] = {}
                        for row in rows:
                            if isinstance(row, dict):
                                tname = str(row.get("tissueSiteDetailId", "")).strip()
                                if tname:
                                    all_tissues[tname] = round(_safe_float(row.get("median"), 0.0), 3)
                        matched_tissues, ctx_matched = _filter_expression_by_context(
                            all_tissues,
                            tissue_uberon_id=tissue_norm,
                            cell_type_cl_id=cell_norm,
                        )
                        if ctx_matched:
                            max_tpm = max(matched_tissues.values(), default=0.0)
                            entry: dict[str, Any] = {
                                "gene": gene,
                                "gencode_id": gencode_id,
                                "source": "GTEx",
                                "tissue_uberon_id": tissue_norm,
                                "cell_type_cl_id": cell_norm,
                                "context_matched": True,
                                "expressed": max_tpm >= 1.0,
                                "median_tpm": max_tpm,
                                "tissues": matched_tissues,
                            }
                            return self._cache_and_tag_live("expression", context_key, entry)
                        if source == "gtex":
                            entry = {
                                "gene": gene,
                                "gencode_id": gencode_id,
                                "source": "GTEx",
                                "tissue_uberon_id": tissue_norm,
                                "cell_type_cl_id": cell_norm,
                                "context_matched": False,
                                "expressed": None,
                                "median_tpm": None,
                                "tissues": {},
                            }
                            return self._cache_and_tag_live("expression", context_key, entry)
                except (BioGatewayError, httpx.HTTPError, ValueError):
                    if source == "gtex":
                        return None
            elif source == "gtex":
                return None

        if source in ("auto", "hpa"):
            url = (
                "https://www.proteinatlas.org/api/search_download.php"
                f"?search={quote(gene, safe='')}&format=json&columns=g,eg,rnatsm,rnablm&compress=no"
            )
            try:
                raw = await self._fetch_json_bounded(url, headers={"Accept": "application/json"})
            except (BioGatewayError, httpx.HTTPError, ValueError):
                return None
            raw_hpa = raw.get("data")
            hpa_rows: list[Any] = raw_hpa if isinstance(raw_hpa, list) else []
            for row in hpa_rows:
                if isinstance(row, dict) and str(row.get("Gene", "")).strip().upper() == gene:
                    rna_tsm = row.get("RNA tissue specific nTPM") or {}
                    rna_blm = row.get("RNA blood cell specific nTPM") or {}
                    combined_map: dict[str, float] = {}
                    for d in (rna_tsm, rna_blm):
                        if isinstance(d, Mapping):
                            for k, v in d.items():
                                combined_map[str(k)] = round(_safe_float(v, 0.0), 3)
                    matched_hpa, ctx_matched = _filter_expression_by_context(
                        combined_map,
                        tissue_uberon_id=tissue_norm,
                        cell_type_cl_id=cell_norm,
                    )
                    max_ntpm = max(matched_hpa.values(), default=0.0) if ctx_matched else None
                    entry = {
                        "gene": gene,
                        "source": "HPA",
                        "tissue_uberon_id": tissue_norm,
                        "cell_type_cl_id": cell_norm,
                        "context_matched": ctx_matched,
                        "expressed": (max_ntpm >= 1.0) if max_ntpm is not None else None,
                        "median_tpm": max_ntpm,
                        "tissues": matched_hpa,
                    }
                    return self._cache_and_tag_live("expression", context_key, entry)
        return None

    async def get_entity_record(self, registry: str, accession: str) -> dict[str, Any] | None:
        reg = registry.strip().lower()
        acc = accession.strip()
        if not reg or not acc:
            return None
        if reg == "uniprot":
            return await self.get_uniprot_entry(acc)
        if reg == "hgnc":
            return await self.get_hgnc_entry(acc)
        if reg == "ncbi_tax":
            return await self.get_ncbi_tax_entry(acc)
        if reg == "pdb":
            return await self.get_pdb_entry(acc)
        if reg in {"alphafold", "afdb"}:
            return await self.get_alphafold_entry(acc)
        if reg == "pubchem":
            return await self.get_pubchem_entry(acc)
        if reg == "reactome":
            return await self.get_reactome_pathway(acc)
        return self._lookup_local(reg, acc)

    async def resolve_citation(self, citation_id: str) -> dict[str, Any] | None:
        raw = citation_id.strip()
        if not raw:
            return None
        if raw.upper().startswith("PMID:"):
            ns, ident = "pubmed", raw[5:].strip()
        elif raw.isdigit():
            ns, ident = "pubmed", raw
        elif raw.lower().startswith("doi:"):
            ns, ident = "doi", raw[4:].strip()
        elif "/" in raw:
            ns, ident = "doi", raw
        else:
            return None

        local = self._lookup_local(ns, ident)
        if local is not None:
            return local
        if not self._allow_network:
            return None

        if ns == "pubmed":
            url = (
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
                f"?db=pubmed&id={quote(ident, safe='')}&retmode=json"
            )
            data = await self._fetch_json_bounded(url)
            result = (data.get("result") or {}).get(ident)
            if not isinstance(result, dict) or result.get("error"):
                return None
            record = {
                "pmid": ident,
                "title": str(result.get("title", "")),
                "resolved": True,
            }
            return self._cache_and_tag_live("pubmed", ident, record)

        url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/search?query=DOI:{quote(ident, safe='')}&format=json"
        data = await self._fetch_json_bounded(url)
        hits = ((data.get("resultList") or {}).get("result")) or []
        if not hits:
            return None
        first = hits[0] if isinstance(hits[0], dict) else {}
        record = {
            "doi": ident,
            "title": str(first.get("title", "")),
            "resolved": True,
        }
        return self._cache_and_tag_live("doi", ident, record)
