"""Europe PMC & PubMed literature fetching for VIBE (reusing BioGatewayClient SSRF guards)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from agentic_science_core.schemas import LiteratureReference

from .bio_gateway import BioGatewayClient

_STOPWORDS: frozenset[str] = frozenset(
    {
        "about", "across", "against", "along", "also", "among", "analysis", "analyze",
        "and", "are", "been", "between", "both", "but", "can", "classic", "classical", "compare",
        "comparison", "constraints", "context", "design", "distinct", "does", "each",
        "established", "explicitly", "experiment", "facts", "for", "from", "have",
        "identify", "into", "known", "like", "mechanistic", "more", "most", "must", "need", "not",
        "only", "other", "over", "parameters", "propose", "role", "separate", "should",
        "smallest", "specific", "than", "that", "the", "their", "them", "then", "these",
        "this", "those", "through", "under", "using", "versus", "what", "when", "where",
        "which", "while", "with", "within", "without",
    }
)
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9\-]{2,30}")


@dataclass
class BioLiteratureFetchResult:
    """Result container matching core orchestrator's `fetch_literature_ex` contract."""

    papers: list[LiteratureReference] = field(default_factory=list)
    error: str | None = None


def build_bio_search_query(raw_query: str, *, max_terms: int = 8) -> str:
    """Extract concise biomedical search keywords from a long problem statement."""
    cleaned = " ".join(str(raw_query or "").split())
    if len(cleaned) <= 80:
        return cleaned
    seen: set[str] = set()
    terms: list[str] = []
    for match in _TOKEN_RE.finditer(cleaned):
        tok = match.group(0)
        low = tok.lower()
        if low in _STOPWORDS or low in seen:
            continue
        seen.add(low)
        terms.append(tok)
        if len(terms) >= max_terms:
            break
    return " ".join(terms) if terms else cleaned[:80]


def _parse_europepmc_results(payload: dict[str, Any], *, max_results: int) -> list[LiteratureReference]:
    raw_list = ((payload.get("resultList") or {}).get("result")) or []
    if not isinstance(raw_list, list):
        return []
    papers: list[LiteratureReference] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip().rstrip(".")
        if not title:
            continue
        pmid = str(item.get("pmid") or "").strip()
        pmcid = str(item.get("pmcid") or "").strip()
        doi = str(item.get("doi") or "").strip()
        ident = f"PMID:{pmid}" if pmid else (pmcid or doi or title[:32])
        if pmid:
            url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        elif pmcid:
            url = f"https://europepmc.org/article/PMC/{pmcid}"
        elif doi:
            url = f"https://doi.org/{doi}"
        else:
            continue

        author_str = str(item.get("authorString") or "").strip()
        authors = [a.strip() for a in author_str.split(",") if a.strip()][:8]
        published = str(item.get("firstPublicationDate") or item.get("pubYear") or "").strip()
        summary = str(item.get("abstractText") or "").strip()
        summary = re.sub(r"<[^>]+>", "", summary)
        summary = " ".join(summary.split())
        source = str(item.get("source") or "EuropePMC").strip()
        papers.append(
            LiteratureReference(
                arxiv_id=ident,
                title=title,
                authors=authors,
                published=published,
                primary_category=f"bio:{source}",
                summary=summary[:1200],
                url=url,
                reference_id=pmid or pmcid or doi,
            )
        )
        if len(papers) >= max_results:
            break
    return papers


def _parse_pubmed_summaries(payload: dict[str, Any], pmids: list[str]) -> list[LiteratureReference]:
    result = payload.get("result") or {}
    if not isinstance(result, dict):
        return []
    papers: list[LiteratureReference] = []
    for pmid in pmids:
        entry = result.get(pmid)
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip().rstrip(".")
        if not title:
            continue
        raw_authors = entry.get("authors") or []
        authors = [
            str(a.get("name")).strip()
            for a in raw_authors
            if isinstance(a, dict) and a.get("name")
        ][:8]
        published = str(entry.get("pubdate") or "").strip()
        journal = str(entry.get("source") or "PubMed").strip()
        papers.append(
            LiteratureReference(
                arxiv_id=f"PMID:{pmid}",
                title=title,
                authors=authors,
                published=published,
                primary_category=f"bio:{journal}",
                summary=f"Published in {journal} ({published}).",
                url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                reference_id=pmid,
            )
        )
    return papers


async def fetch_bio_literature_ex(
    query: str,
    *,
    max_results: int = 4,
    gateway: BioGatewayClient | None = None,
) -> BioLiteratureFetchResult:
    """Query Europe PMC (primary) with PubMed E-utilities fallback via SSRF-hardened BioGatewayClient."""
    limit = max(1, min(10, int(max_results)))
    compact_query = build_bio_search_query(query)
    if not compact_query:
        return BioLiteratureFetchResult(papers=[], error=None)

    gw = gateway if gateway is not None else BioGatewayClient(allow_network=True)
    last_error: str | None = None

    # 1. Primary: Europe PMC REST API (covers PubMed, PMC, bioRxiv/medRxiv in one JSON request)
    epmc_url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query={quote(compact_query)}&format=json&pageSize={limit}&resultType=core&sort=CITED%20desc"
    )
    try:
        epmc_data = await gw._fetch_json_bounded(epmc_url)
        papers = _parse_europepmc_results(epmc_data, max_results=limit)
        if papers:
            return BioLiteratureFetchResult(papers=papers, error=None)
    except Exception as exc:  # noqa: BLE001
        last_error = f"EuropePMC:{type(exc).__name__}"

    # 2. Fallback: PubMed E-utilities (esearch + esummary)
    esearch_url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
        f"?db=pubmed&retmode=json&sort=relevance&retmax={limit}&term={quote(compact_query)}"
    )
    try:
        esearch_data = await gw._fetch_json_bounded(esearch_url)
        pmids = [
            str(pid).strip()
            for pid in ((esearch_data.get("esearchresult") or {}).get("idlist") or [])
            if str(pid).strip()
        ][:limit]
        if pmids:
            esummary_url = (
                "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
                f"?db=pubmed&retmode=json&id={quote(','.join(pmids))}"
            )
            esummary_data = await gw._fetch_json_bounded(esummary_url)
            papers = _parse_pubmed_summaries(esummary_data, pmids)
            if papers:
                return BioLiteratureFetchResult(papers=papers, error=None)
        return BioLiteratureFetchResult(papers=[], error=None)
    except Exception as exc:  # noqa: BLE001
        fb_err = f"PubMed:{type(exc).__name__}"
        return BioLiteratureFetchResult(
            papers=[],
            error=f"{last_error}; {fb_err}" if last_error else fb_err,
        )


async def fetch_bio_literature(
    query: str,
    *,
    max_results: int = 4,
    gateway: BioGatewayClient | None = None,
) -> list[LiteratureReference]:
    res = await fetch_bio_literature_ex(query, max_results=max_results, gateway=gateway)
    return res.papers
