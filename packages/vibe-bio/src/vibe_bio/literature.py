"""Europe PMC & PubMed literature fetching for VIBE (reusing BioGatewayClient SSRF guards)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET  # nosec B405
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from agentic_science_core.schemas import LiteratureReference
from agentic_science_sandbox.env import get_env
from pydantic import BaseModel, Field

from .bio_gateway import BioGatewayClient
from .verifiers.bio_kb_verifier import extract_canonical_entities_from_text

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


_PMCID_RE = re.compile(r"\b(PMC\d{4,10})\b", re.IGNORECASE)
_XML_UNSAFE_DECL_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_QUANT_CLAIM_RE = re.compile(
    r"\b(?:IC50|EC50|Kd|Ki|p\s*[<≤]\s*0\.\d+|\d+(?:\.\d+)?\s*(?:-?fold|x|µM|uM|nM|mM|%|g/L))\b",
    re.IGNORECASE,
)
_SECTION_ALIASES: dict[str, tuple[str, ...]] = {
    "abstract": ("abstract",),
    "introduction": ("introduction", "background"),
    "methods": ("method", "material", "experimental", "assay"),
    "results": ("result", "finding"),
    "discussion": ("discussion", "conclusion", "limitation"),
}


def _extract_pmcid(paper: LiteratureReference) -> str:
    for candidate in (paper.reference_id, paper.arxiv_id, paper.url):
        if not candidate:
            continue
        m = _PMCID_RE.search(str(candidate))
        if m is not None:
            return m.group(1).upper()
    return ""


def _normalize_section_name(title: str) -> str:
    low = (title or "").strip().lower()
    for canon, aliases in _SECTION_ALIASES.items():
        if any(a in low for a in aliases):
            return canon
    return ""


def parse_europepmc_fulltext_xml(xml_text: str) -> dict[str, Any]:
    """Safely parse JATS/Europe PMC full-text XML into sections, quantitative claims, and bio entities."""
    if not xml_text or not xml_text.strip():
        return {"sections": {}, "quantitative_claims": [], "extracted_entities": []}
    if _XML_UNSAFE_DECL_RE.search(xml_text) is not None:
        raise ValueError("Refusing to parse XML containing DOCTYPE or ENTITY declarations.")

    # Guarded against XXE/entity expansion above via _XML_UNSAFE_DECL_RE (bandit B314).
    root = ET.fromstring(xml_text)  # nosec B314
    sections: dict[str, str] = {}
    all_text_chunks: list[str] = []

    for elem in root.iter():
        tag = elem.tag.split("}")[-1].lower()
        if tag == "abstract":
            txt = " ".join(" ".join(elem.itertext()).split())
            if txt and "abstract" not in sections:
                sections["abstract"] = txt[:2000]
                all_text_chunks.append(txt)
        elif tag == "sec":
            sec_title = ""
            for child in elem:
                if child.tag.split("}")[-1].lower() == "title":
                    sec_title = " ".join(" ".join(child.itertext()).split())
                    break
            norm_sec = _normalize_section_name(sec_title)
            if norm_sec and norm_sec not in sections:
                body_txt = " ".join(" ".join(elem.itertext()).split())
                if sec_title and body_txt.startswith(sec_title):
                    body_txt = body_txt[len(sec_title) :].strip()
                if body_txt:
                    sections[norm_sec] = body_txt[:2500]
                    all_text_chunks.append(body_txt)

    if not all_text_chunks:
        fallback_txt = " ".join(" ".join(root.itertext()).split())
        if fallback_txt:
            all_text_chunks.append(fallback_txt[:10_000])

    full_text = "\n".join(all_text_chunks)
    quant_claims: list[str] = []
    seen_claims: set[str] = set()
    for sentence in re.split(r"(?<=[.!?])\s+", full_text):
        cleaned = sentence.strip()
        if 20 <= len(cleaned) <= 320 and _QUANT_CLAIM_RE.search(cleaned) is not None:
            if cleaned not in seen_claims:
                seen_claims.add(cleaned)
                quant_claims.append(cleaned)
                if len(quant_claims) >= 12:
                    break

    entities = extract_canonical_entities_from_text(full_text)
    return {
        "sections": sections,
        "quantitative_claims": quant_claims,
        "extracted_entities": [f"{e.registry}:{e.accession}" for e in entities],
    }


async def fetch_europepmc_fulltext_xml(
    pmcid: str,
    *,
    gateway: BioGatewayClient | None = None,
) -> str | None:
    """Fetch Open-Access full-text JATS XML for a PMCID from Europe PMC via SSRF-hardened BioGatewayClient."""
    clean = pmcid.strip().upper()
    if not _PMCID_RE.fullmatch(clean):
        return None
    gw = gateway if gateway is not None else BioGatewayClient(allow_network=True)
    url = f"https://www.ebi.ac.uk/europepmc/webservices/rest/{quote(clean, safe='')}/fullTextXML"
    try:
        return await gw._fetch_text_bounded(url, headers={"Accept": "application/xml,text/xml"})
    except Exception:  # noqa: BLE001
        return None


class BioPaperExtraction(BaseModel):
    """Structured biological grounding extracted from a Europe PMC / PubMed reference record."""

    reference_id: str = ""
    identifier: str = ""
    pmcid: str = ""
    title: str = ""
    authors: list[str] = Field(default_factory=list)
    published: str = ""
    url: str = ""
    summary: str = ""
    sections: dict[str, str] = Field(default_factory=dict)
    quantitative_claims: list[str] = Field(default_factory=list)
    extracted_entities: list[str] = Field(default_factory=list)
    source: str = "europepmc_pubmed"

    @property
    def arxiv_id(self) -> str:
        return self.identifier

    @property
    def source_format(self) -> str:
        return self.source


async def extract_bio_reference_source(
    paper: LiteratureReference,
    *,
    gateway: BioGatewayClient | None = None,
    fetch_fulltext: bool | None = None,
) -> BioPaperExtraction | None:
    """Build a structured biological extraction from Europe PMC full-text XML (when available) or abstract metadata."""
    if not paper.title and not paper.summary:
        return None

    pmcid = _extract_pmcid(paper)
    sections: dict[str, str] = {}
    quant_claims: list[str] = []
    source_tag = "europepmc_pubmed"
    entities_list = [
        f"{e.registry}:{e.accession}"
        for e in extract_canonical_entities_from_text(paper.title, paper.summary)
    ]

    should_fetch_xml = (
        fetch_fulltext
        if fetch_fulltext is not None
        else (
            bool(pmcid)
            and (
                gateway is not None
                or get_env("BIO_GATEWAY_NETWORK", "").strip().lower() in {"1", "true", "yes"}
            )
        )
    )
    if pmcid and should_fetch_xml:
        xml_text = await fetch_europepmc_fulltext_xml(pmcid, gateway=gateway)
        if xml_text:
            try:
                parsed = parse_europepmc_fulltext_xml(xml_text)
                sections = dict(parsed.get("sections") or {})
                quant_claims = list(parsed.get("quantitative_claims") or [])
                for ent in parsed.get("extracted_entities") or []:
                    if ent not in entities_list:
                        entities_list.append(str(ent))
                source_tag = "europepmc_fulltext_xml"
            except (ET.ParseError, ValueError):
                pass

    return BioPaperExtraction(
        reference_id=paper.reference_id or paper.arxiv_id,
        identifier=paper.arxiv_id,
        pmcid=pmcid,
        title=paper.title,
        authors=list(paper.authors),
        published=paper.published,
        url=paper.url,
        summary=paper.summary or sections.get("abstract", ""),
        sections=sections,
        quantitative_claims=quant_claims,
        extracted_entities=entities_list,
        source=source_tag,
    )


def format_bio_literature_grounding(extractions: Sequence[Any], problem: str) -> str:
    """Render structured biological literature extractions into a grounding prompt block."""
    del problem
    if not extractions:
        return ""
    lines: list[str] = ["Pinned Biological Literature Grounding (Europe PMC / PubMed):"]
    for ext in extractions[:8]:
        title = str(getattr(ext, "title", "") or "").strip()
        ident = str(getattr(ext, "identifier", "") or getattr(ext, "reference_id", "") or "").strip()
        pub = str(getattr(ext, "published", "") or "").strip()
        summary = str(getattr(ext, "summary", "") or "").strip()
        ents = getattr(ext, "extracted_entities", None) or []
        sections = getattr(ext, "sections", None) or {}
        q_claims = getattr(ext, "quantitative_claims", None) or []
        header = f"- [{ident}] {title}" if ident else f"- {title}"
        if pub:
            header += f" ({pub})"
        lines.append(header)
        if summary:
            lines.append(f"  Summary: {summary[:400]}")
        if isinstance(sections, dict):
            for sec_name in ("methods", "results"):
                sec_txt = str(sections.get(sec_name) or "").strip()
                if sec_txt:
                    lines.append(f"  {sec_name.title()}: {sec_txt[:350]}")
        if q_claims:
            lines.append("  Quantitative Claims: " + " | ".join(str(c)[:160] for c in q_claims[:4]))
        if ents:
            lines.append(f"  Canonical IDs detected: {', '.join(str(e) for e in ents[:12])}")
    return "\n".join(lines)


_PUBMED_HOSTS = {"pubmed.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov"}
_PUBMED_PATH_RE = re.compile(r"^/(?:pubmed/)?(\d{5,10})/?$")
_EUROPEPMC_HOSTS = {"europepmc.org", "www.europepmc.org", "pmc.ncbi.nlm.nih.gov", "www.ncbi.nlm.nih.gov"}
_EUROPEPMC_PMC_RE = re.compile(r"^/(?:article/PMC|pmc/articles|articles)/(PMC\d{4,12})/?$", re.IGNORECASE)
_EUROPEPMC_MED_RE = re.compile(r"^/article/MED/(\d{5,10})/?$", re.IGNORECASE)
_BIORXIV_HOSTS = {"biorxiv.org", "www.biorxiv.org", "medrxiv.org", "www.medrxiv.org"}
_BIORXIV_PATH_RE = re.compile(
    r"^/content/(10\.1101/[A-Za-z0-9._-]+?)(?:v\d+)?(?:\.(?:full\.pdf|full|abstract|pdf|html))?/?$",
    re.IGNORECASE,
)


def extract_pubmed_id(url: str) -> str | None:
    """Extract a PubMed PMID from a PubMed URL, or return None."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().rstrip(".")
    if host not in _PUBMED_HOSTS:
        return None
    m = _PUBMED_PATH_RE.match(parts.path)
    return m.group(1) if m else None


def extract_europepmc_id(url: str) -> str | None:
    """Extract a PMCID (e.g. 'PMC1234567') or 'MED:<pmid>' from an Europe PMC / PMC URL."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().rstrip(".")
    if host not in _EUROPEPMC_HOSTS:
        return None
    m_pmc = _EUROPEPMC_PMC_RE.match(parts.path)
    if m_pmc:
        return m_pmc.group(1).upper()
    if host in {"europepmc.org", "www.europepmc.org"}:
        m_med = _EUROPEPMC_MED_RE.match(parts.path)
        if m_med:
            return f"MED:{m_med.group(1)}"
    return None


def extract_biorxiv_doi(url: str) -> str | None:
    """Extract a bioRxiv / medRxiv DOI (10.1101/...) from a preprint URL, or return None."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().rstrip(".")
    if host not in _BIORXIV_HOSTS:
        return None
    m = _BIORXIV_PATH_RE.match(parts.path)
    return m.group(1) if m else None


async def resolve_from_pubmed(
    pmid: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> LiteratureReference:
    """Resolve a PubMed PMID into a ``LiteratureReference`` via NCBI E-utilities."""
    del http_client
    from agentic_science_core.paper_resolver import PaperResolutionError

    gw = BioGatewayClient(allow_network=True)
    url = (
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
        f"?db=pubmed&retmode=json&id={quote(pmid, safe='')}"
    )
    try:
        data = await gw._fetch_json_bounded(url)
    except Exception as exc:  # noqa: BLE001
        raise PaperResolutionError(f"Could not fetch PubMed metadata for PMID:{pmid}.") from exc
    papers = _parse_pubmed_summaries(data, [pmid])
    if not papers:
        raise PaperResolutionError(f"PubMed record PMID:{pmid} was not found.")
    return papers[0].model_copy(update={"user_added": True})


async def resolve_from_europepmc(
    ident: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> LiteratureReference:
    """Resolve an Europe PMC PMCID or MED:<pmid> while preserving PMCID for JATS XML extraction."""
    del http_client
    from agentic_science_core.paper_resolver import PaperResolutionError

    clean = ident.strip()
    is_pmc = clean.upper().startswith("PMC")
    if is_pmc:
        pmcid = clean.upper()
        epmc_query = f"PMCID:{pmcid}"
    elif clean.upper().startswith("MED:"):
        pmid = clean.split(":", 1)[1].strip()
        pmcid = ""
        epmc_query = f"EXT_ID:{pmid} AND SRC:MED"
    else:
        raise PaperResolutionError(f"Invalid Europe PMC identifier: {ident!r}.")

    gw = BioGatewayClient(allow_network=True)
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query={quote(epmc_query, safe='')}&format=json&pageSize=1&resultType=core"
    )
    try:
        data = await gw._fetch_json_bounded(url)
    except Exception as exc:  # noqa: BLE001
        raise PaperResolutionError(f"Could not fetch Europe PMC metadata for {clean}.") from exc
    papers = _parse_europepmc_results(data, max_results=1)
    if not papers:
        raise PaperResolutionError(f"Europe PMC record {clean} was not found.")
    paper = papers[0]
    updates: dict[str, Any] = {"user_added": True}
    if is_pmc:
        # Always preserve PMCID in the reference URL & reference_id so JATS full-text XML extraction triggers.
        updates["url"] = f"https://europepmc.org/article/PMC/{pmcid}"
        updates["reference_id"] = pmcid
        if not paper.arxiv_id.upper().startswith("PMC"):
            updates["arxiv_id"] = pmcid
    return paper.model_copy(update=updates)


async def resolve_from_biorxiv(
    doi: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> LiteratureReference:
    """Resolve a bioRxiv / medRxiv DOI into a ``LiteratureReference`` via Europe PMC."""
    del http_client
    from agentic_science_core.paper_resolver import PaperResolutionError

    clean_doi = doi.strip()
    gw = BioGatewayClient(allow_network=True)
    epmc_query = f'DOI:"{clean_doi}"'
    url = (
        "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        f"?query={quote(epmc_query, safe='')}&format=json&pageSize=1&resultType=core"
    )
    try:
        data = await gw._fetch_json_bounded(url)
    except Exception as exc:  # noqa: BLE001
        raise PaperResolutionError(f"Could not fetch bioRxiv/medRxiv metadata for DOI:{clean_doi}.") from exc
    papers = _parse_europepmc_results(data, max_results=1)
    if not papers:
        raise PaperResolutionError(f"bioRxiv/medRxiv preprint DOI:{clean_doi} was not found.")
    return papers[0].model_copy(update={"user_added": True})


def register_bio_url_resolvers() -> None:
    """Register biomedical URL resolvers (PubMed, Europe PMC, bioRxiv/medRxiv) with core paper_resolver."""
    from agentic_science_core.paper_resolver import register_url_resolver

    register_url_resolver("pubmed", extract_pubmed_id, resolve_from_pubmed)
    register_url_resolver("europepmc", extract_europepmc_id, resolve_from_europepmc)
    register_url_resolver("biorxiv", extract_biorxiv_doi, resolve_from_biorxiv)
