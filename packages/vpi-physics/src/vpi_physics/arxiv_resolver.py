"""Physics-domain arXiv URL resolver adapter registered with ``backend.paper_resolver``."""

from __future__ import annotations

import html
import re
from urllib.parse import quote, urlsplit

import httpx
from agentic_science_core.schemas import ArxivPaper

from vpi_physics.arxiv_client import ATOM_NS, _parse_atom

_ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org", "ar5iv.org", "ar5iv.labs.arxiv.org"}
_ARXIV_PATH_RE = re.compile(
    r"^/(?:abs|pdf|html|src)/((?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Za-z-]+)?/\d{7})(?:v\d+)?)(?:\.pdf)?/?$"
)


def _clean_text(text: str, limit: int) -> str:
    collapsed = " ".join(html.unescape(text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1] + "…"


def extract_arxiv_id(url: str) -> str | None:
    """Extract an arXiv identifier from an arXiv/ar5iv URL, or return None."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().rstrip(".")
    if host not in _ARXIV_HOSTS:
        return None
    m = _ARXIV_PATH_RE.match(parts.path)
    return m.group(1) if m else None


async def resolve_from_arxiv(
    arxiv_id: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> ArxivPaper:
    """Resolve an arXiv identifier into an ``ArxivPaper`` via the arXiv Atom API."""
    from agentic_science_core.paper_resolver import PaperResolutionError, _safe_fetch

    api_url = f"https://export.arxiv.org/api/query?id_list={quote(arxiv_id, safe='/')}"
    body, _ = await _safe_fetch(
        api_url,
        http_client=http_client,
        accept="application/atom+xml,application/xml",
    )
    try:
        root = _parse_atom(body)
    except Exception as exc:
        raise PaperResolutionError("Could not parse arXiv metadata response.") from exc

    entry = root.find("atom:entry", ATOM_NS)
    if entry is None:
        raise PaperResolutionError(f"arXiv paper '{arxiv_id}' was not found.")
    title = _clean_text(entry.findtext("atom:title", default="", namespaces=ATOM_NS) or "", 300)
    if not title:
        raise PaperResolutionError(f"arXiv paper '{arxiv_id}' returned empty metadata.")
    summary = _clean_text(entry.findtext("atom:summary", default="", namespaces=ATOM_NS) or "", 500)
    published = (entry.findtext("atom:published", default="", namespaces=ATOM_NS) or "")[:10]
    authors = [
        _clean_text(a.findtext("atom:name", default="", namespaces=ATOM_NS) or "", 80)
        for a in entry.findall("atom:author", ATOM_NS)
    ]
    authors = [a for a in authors if a][:6]
    cat_el = entry.find("arxiv:primary_category", ATOM_NS)
    primary_cat = cat_el.attrib.get("term", "hep-th") if cat_el is not None else "hep-th"
    canonical_id = arxiv_id
    raw_id = (entry.findtext("atom:id", default="", namespaces=ATOM_NS) or "").strip()
    if "/abs/" in raw_id:
        canonical_id = raw_id.rsplit("/abs/", 1)[-1]
    return ArxivPaper(
        arxiv_id=canonical_id,
        title=title,
        authors=authors,
        published=published,
        primary_category=primary_cat,
        summary=summary,
        key_constraint="",
        url=f"https://arxiv.org/abs/{canonical_id}",
        user_added=True,
    )


def register_arxiv_resolver() -> None:
    """Register the arXiv URL resolver adapter with ``backend.paper_resolver``."""
    from agentic_science_core.paper_resolver import register_url_resolver

    register_url_resolver("arxiv", extract_arxiv_id, resolve_from_arxiv)
