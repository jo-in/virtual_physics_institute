"""SSRF-hardened async read-only HTTP client for public bio knowledge and literature APIs."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from agentic_science_core.llm_provider import get_shared_http_client
from agentic_science_core.security import assert_endpoint_resolves_safely

from .cache import BioGatewayCache

ALLOWED_BIO_GATEWAY_HOSTS: frozenset[str] = frozenset(
    {
        "rest.uniprot.org",
        "eutils.ncbi.nlm.nih.gov",
        "www.ebi.ac.uk",
        "alphafold.ebi.ac.uk",
        "pubchem.ncbi.nlm.nih.gov",
        "rest.genenames.org",
    }
)
MAX_RESPONSE_BYTES: int = 2_000_000
DEFAULT_TIMEOUT_SECONDS: float = 15.0
_AFDB_ENTRY_ID_RE = re.compile(r"^AF-([A-Za-z0-9]+)-F\d+(?:-model_v\d+)?$", re.IGNORECASE)


def normalize_alphafold_uniprot_id(accession: str) -> str:
    """Normalize either a raw UniProt ID ('P04637') or AFDB entry ID ('AF-P04637-F1') to a UniProt ID."""
    cleaned = accession.strip()
    if not cleaned:
        return ""
    match = _AFDB_ENTRY_ID_RE.match(cleaned)
    if match is not None:
        return match.group(1).upper()
    return cleaned.upper()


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
            return cached
        fixture = self._fixtures.get((namespace.strip().lower(), identifier.strip().lower()))
        if fixture is not None:
            return dict(fixture)
        return None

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
            "is_fixture": False,
        }
        self._cache.set("uniprot", acc, entry)
        return entry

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
            "is_fixture": False,
        }
        self._cache.set("hgnc", norm_acc, entry)
        return entry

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
            "is_fixture": False,
        }
        self._cache.set("ncbi_tax", tid, entry)
        return entry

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
            "is_fixture": False,
        }
        self._cache.set("pdb", pid, entry)
        return entry

    async def get_alphafold_entry(self, accession: str) -> dict[str, Any] | None:
        raw_acc = accession.strip()
        if not raw_acc:
            return None
        uniprot_id = normalize_alphafold_uniprot_id(raw_acc)
        if not uniprot_id:
            return None
        local = self._lookup_local("alphafold", raw_acc) or self._lookup_local("alphafold", uniprot_id)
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

        chosen: dict[str, Any] | None = next(
            (e for e in entries if str(e.get("uniprotAccession", "")).upper() == uniprot_id),
            None,
        )
        is_isoform_fallback = False
        if chosen is None:
            chosen = max(
                entries,
                key=lambda e: int(e.get("uniprotEnd") or e.get("sequenceEnd") or 0),
            )
            is_isoform_fallback = True

        max_seq_len = max(
            (int(e.get("uniprotEnd") or e.get("sequenceEnd") or 0) for e in entries),
            default=0,
        )
        sequence = str(chosen.get("uniprotSequence", ""))
        seq_end = int(chosen.get("uniprotEnd") or chosen.get("sequenceEnd") or len(sequence))
        seq_start = int(chosen.get("uniprotStart") or chosen.get("sequenceStart") or (1 if sequence else 0))
        raw_taxid = chosen.get("taxId")
        taxid = int(raw_taxid) if isinstance(raw_taxid, (int, float)) else (int(raw_taxid) if isinstance(raw_taxid, str) and raw_taxid.isdigit() else 0)
        raw_ver = chosen.get("latestVersion")
        latest_version = int(raw_ver) if isinstance(raw_ver, (int, float)) else 0

        entry = {
            "accession": str(chosen.get("entryId", f"AF-{uniprot_id}-F1")),
            "uniprot_accession": str(chosen.get("uniprotAccession", uniprot_id)),
            "entry_name": str(chosen.get("uniprotId", "")),
            "gene": str(chosen.get("gene", "")),
            "organism": str(chosen.get("organismScientificName", "")),
            "ncbi_taxid": taxid,
            "sequence": sequence,
            "sequence_start": seq_start,
            "sequence_end": seq_end,
            "global_plddt": float(chosen.get("globalMetricValue") or 0.0),
            "fraction_plddt_very_low": float(chosen.get("fractionPlddtVeryLow") or 0.0),
            "fraction_plddt_low": float(chosen.get("fractionPlddtLow") or 0.0),
            "fraction_plddt_confident": float(chosen.get("fractionPlddtConfident") or 0.0),
            "fraction_plddt_very_high": float(chosen.get("fractionPlddtVeryHigh") or 0.0),
            "latest_version": latest_version,
            "cif_url": str(chosen.get("cifUrl", "")),
            "pae_doc_url": str(chosen.get("paeDocUrl", "")),
            "is_isoform_fallback": is_isoform_fallback,
            "is_fragment": max_seq_len > 2700,
            "is_fixture": False,
        }
        self._cache.set("alphafold", uniprot_id, entry)
        if raw_acc.lower() != uniprot_id.lower():
            self._cache.set("alphafold", raw_acc, entry)
        return entry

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
            "is_fixture": False,
        }
        self._cache.set("pubchem", clean, entry)
        return entry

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
                "is_fixture": False,
            }
            self._cache.set("pubmed", ident, record)
            return record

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
            "is_fixture": False,
        }
        self._cache.set("doi", ident, record)
        return record
