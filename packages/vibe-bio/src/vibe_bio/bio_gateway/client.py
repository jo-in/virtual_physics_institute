"""SSRF-hardened async read-only HTTP client for public bio knowledge and literature APIs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, urlparse

import httpx
from agentic_science_core.security import assert_endpoint_resolves_safely

from .cache import BioGatewayCache

ALLOWED_BIO_GATEWAY_HOSTS: frozenset[str] = frozenset(
    {
        "rest.uniprot.org",
        "eutils.ncbi.nlm.nih.gov",
        "www.ebi.ac.uk",
        "pubchem.ncbi.nlm.nih.gov",
        "rest.genenames.org",
    }
)
MAX_RESPONSE_BYTES: int = 2_000_000
DEFAULT_TIMEOUT_SECONDS: float = 15.0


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
            (ns.strip().lower(), ident.strip()): dict(val)
            for (ns, ident), val in (offline_fixtures or {}).items()
        }
        self._allow_network = allow_network
        self._timeout = max(2.0, min(60.0, float(timeout_seconds)))

    async def _fetch_json_bounded(self, url: str, *, headers: dict[str, str] | None = None) -> dict[str, Any]:
        validate_bio_gateway_url(url)
        await assert_endpoint_resolves_safely("vibe_bio_gateway", url)
        async with httpx.AsyncClient(timeout=self._timeout, follow_redirects=False) as client:
            async with client.stream("GET", url, headers=headers or {}) as response:
                response.raise_for_status()
                chunks: list[bytes] = []
                total = 0
                async for chunk in response.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_RESPONSE_BYTES:
                        raise BioGatewayError(f"Bio Gateway response exceeded {MAX_RESPONSE_BYTES} bytes.")
                    chunks.append(chunk)
        parsed = json.loads(b"".join(chunks).decode("utf-8"))
        return parsed if isinstance(parsed, dict) else {"data": parsed}

    def _lookup_local(self, namespace: str, identifier: str) -> dict[str, Any] | None:
        cached = self._cache.get(namespace, identifier)
        if cached is not None:
            return cached
        fixture = self._fixtures.get((namespace.strip().lower(), identifier.strip()))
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

    async def get_entity_record(self, registry: str, accession: str) -> dict[str, Any] | None:
        reg = registry.strip().lower()
        acc = accession.strip()
        if not reg or not acc:
            return None
        if reg == "uniprot":
            return await self.get_uniprot_entry(acc)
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
