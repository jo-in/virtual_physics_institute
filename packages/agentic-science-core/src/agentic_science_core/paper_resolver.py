"""SSRF-safe research paper metadata resolver from arXiv, DOI, and publisher URLs."""

from __future__ import annotations

import asyncio
import html
import json
import re
import socket
import zlib
from collections.abc import Awaitable, Callable
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpx

from .llm_provider import get_shared_http_client
from .schemas import ArxivPaper
from .security import _INTERNAL_SUFFIXES, _ip_is_public, _is_loopback_host, _literal_ip

_MAX_URL_CHARS = 2048
_MAX_FETCH_BYTES = 512_000
_MAX_REDIRECTS = 3
_USER_AGENT = "VirtualPhysicsInstitute/1.0 (+https://github.com/jo-in/virtual_physics_institute)"

_DOI_HOSTS = {"doi.org", "www.doi.org", "dx.doi.org"}
_DOI_RE = re.compile(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
_JATS_TAG_RE = re.compile(r"<[^>]+>")

UrlMatcher = Callable[[str], str | None]
UrlResolverFn = Callable[..., Awaitable[ArxivPaper]]
_URL_RESOLVERS: dict[str, tuple[UrlMatcher, UrlResolverFn]] = {}
_DEFAULT_RESOLVERS_LOADED = False


def register_url_resolver(
    name: str,
    matcher: UrlMatcher,
    handler: UrlResolverFn,
) -> None:
    """Register a domain-specific URL/identifier paper metadata resolver."""
    _URL_RESOLVERS[name] = (matcher, handler)


def _ensure_default_resolvers() -> None:
    global _DEFAULT_RESOLVERS_LOADED
    _DEFAULT_RESOLVERS_LOADED = True


class PaperResolutionError(ValueError):
    """Raised when a reference URL is invalid, unsafe, unreachable, or lacks paper metadata."""


def validate_public_reference_url(url: str) -> str:
    """Validate that `url` is a public http(s) URL without credentials or internal hosts."""
    candidate = (url or "").strip()
    if not candidate:
        raise PaperResolutionError("Reference URL is required.")
    if len(candidate) > _MAX_URL_CHARS:
        raise PaperResolutionError("Reference URL exceeds maximum length.")
    try:
        parts = urlsplit(candidate)
        host = (parts.hostname or "").lower().rstrip(".")
        _ = parts.port
    except ValueError as exc:
        raise PaperResolutionError("Reference URL is malformed.") from exc

    if parts.scheme not in {"http", "https"} or not host:
        raise PaperResolutionError("Reference URL must use http:// or https://.")
    if parts.username or parts.password:
        raise PaperResolutionError("Reference URL must not embed credentials.")

    ip = _literal_ip(host)
    if ip is not None:
        if not _ip_is_public(ip):
            raise PaperResolutionError("Reference URL must not point to a private or loopback IP.")
    elif _is_loopback_host(host) or host.endswith(_INTERNAL_SUFFIXES) or "." not in host:
        raise PaperResolutionError("Reference URL must point to a public hostname.")
    return candidate


async def _assert_public_host(host: str) -> list[str]:
    """Verify via DNS that `host` resolves exclusively to public IP addresses.

    Returns the deduplicated list of validated public IP strings (or `[]` for literal public IPs)
    so callers can pin TCP dialing via `_PinnedIPAsyncTransport` (`vpi_pinned_ip`).
    """
    ip = _literal_ip(host)
    if ip is not None:
        if not _ip_is_public(ip):
            raise PaperResolutionError("Reference URL must not point to a private or loopback IP.")
        return []
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise PaperResolutionError(f"Could not resolve host '{host}'.") from exc
    if not infos:
        raise PaperResolutionError(f"Could not resolve host '{host}'.")
    validated_ips: list[str] = []
    for info in infos:
        resolved = _literal_ip(str(info[4][0]))
        if resolved is None or not _ip_is_public(resolved):
            raise PaperResolutionError("Reference URL resolves to a non-public IP address.")
        ip_str = str(resolved)
        if ip_str not in validated_ips:
            validated_ips.append(ip_str)
    return validated_ips


async def _read_response_bounded(
    resp: httpx.Response,
    max_bytes: int,
    *,
    truncate: bool,
) -> bytes:
    """Stream an HTTP response body with a strict memory cap even under gzip/deflate Content-Encoding."""
    if resp.is_stream_consumed:
        data = resp.content
        if len(data) > max_bytes:
            if truncate:
                return data[:max_bytes]
            raise PaperResolutionError("Response body exceeds maximum allowed size.")
        return data

    enc = resp.headers.get("content-encoding", "").strip().lower()
    buf = bytearray()
    if enc in {"", "identity"}:
        async for chunk in resp.aiter_raw():
            if not chunk:
                continue
            remaining = max_bytes - len(buf)
            if len(chunk) > remaining:
                if truncate:
                    buf.extend(chunk[:remaining])
                    return bytes(buf)
                raise PaperResolutionError("Response body exceeds maximum allowed size.")
            buf.extend(chunk)
            if truncate and len(buf) >= max_bytes:
                return bytes(buf)
        return bytes(buf)

    if enc in {"gzip", "x-gzip", "deflate"}:
        wbits = (zlib.MAX_WBITS | 32) if "gzip" in enc else zlib.MAX_WBITS
        decompressor = zlib.decompressobj(wbits)
        raw_bytes_read = 0
        max_raw_bytes = max_bytes + 1024
        try:
            async for chunk in resp.aiter_raw():
                if not chunk:
                    continue
                raw_bytes_read += len(chunk)
                if raw_bytes_read > max_raw_bytes:
                    raise PaperResolutionError(
                        "Compressed response body exceeds maximum allowed wire size."
                    )
                remaining = max_bytes - len(buf)
                limit = remaining if truncate else remaining + 1
                if limit <= 0:
                    if truncate:
                        return bytes(buf)
                    raise PaperResolutionError("Response body exceeds maximum allowed size.")
                out = decompressor.decompress(chunk, limit)
                buf.extend(out)
                if len(buf) > max_bytes:
                    raise PaperResolutionError("Response body exceeds maximum allowed size.")
                if decompressor.unconsumed_tail:
                    if truncate:
                        return bytes(buf[:max_bytes])
                    raise PaperResolutionError("Response body exceeds maximum allowed size.")
                if truncate and len(buf) >= max_bytes:
                    return bytes(buf[:max_bytes])
            remaining = max_bytes - len(buf)
            tail = decompressor.flush(remaining if truncate else remaining + 1)
            buf.extend(tail)
            if len(buf) > max_bytes:
                if truncate:
                    return bytes(buf[:max_bytes])
                raise PaperResolutionError("Response body exceeds maximum allowed size.")
        except zlib.error as exc:
            raise PaperResolutionError("Failed to decompress HTTP response body.") from exc
        return bytes(buf)

    raise PaperResolutionError(f"Unsupported Content-Encoding: {enc!r}.")


async def _safe_fetch(
    url: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    accept: str = "text/html,application/xhtml+xml,application/xml,application/json",
    timeout: float = 8.0,
    max_bytes: int = _MAX_FETCH_BYTES,
) -> tuple[str, str]:
    """Fetch `url` while validating every redirect hop against SSRF rules and capping streamed body size."""
    client = http_client if http_client is not None else get_shared_http_client()
    current = validate_public_reference_url(url)

    try:
        async with asyncio.timeout(timeout):
            for _ in range(_MAX_REDIRECTS + 1):
                host = (urlsplit(current).hostname or "").lower().rstrip(".")
                pinned_ips = await _assert_public_host(host)
                req_kwargs: dict[str, Any] = {
                    "headers": {
                        "User-Agent": _USER_AGENT,
                        "Accept": accept,
                        "Accept-Encoding": "identity",
                    },
                    "timeout": timeout,
                    "follow_redirects": False,
                }
                if pinned_ips and isinstance(client, httpx.AsyncClient):
                    req_kwargs["extensions"] = {"vpi_pinned_ip": pinned_ips[0]}
                async with client.stream("GET", current, **req_kwargs) as resp:
                    if resp.status_code in {301, 302, 303, 307, 308}:
                        location = resp.headers.get("location", "").strip()
                        if not location:
                            raise PaperResolutionError("Redirect response lacked a Location header.")
                        current = validate_public_reference_url(urljoin(current, location))
                        continue

                    if resp.status_code >= 400:
                        raise PaperResolutionError(f"Remote server returned HTTP {resp.status_code}.")

                    raw_bytes = await _read_response_bounded(resp, max_bytes, truncate=True)
                    encoding = resp.encoding or "utf-8"
                    try:
                        decoded = raw_bytes.decode(encoding, errors="replace")
                    except LookupError:
                        decoded = raw_bytes.decode("utf-8", errors="replace")
                    return decoded, current
    except PaperResolutionError:
        raise
    except TimeoutError as exc:
        raise PaperResolutionError("Timed out while fetching URL.") from exc
    except httpx.HTTPError as exc:
        raise PaperResolutionError(f"Failed to fetch URL: {type(exc).__name__}.") from exc

    raise PaperResolutionError("Too many redirects while resolving URL.")


def extract_arxiv_id(url: str) -> str | None:
    """Extract an arXiv identifier from an arXiv/ar5iv URL via registered physics resolver."""
    _ensure_default_resolvers()
    entry = _URL_RESOLVERS.get("arxiv")
    if entry is None:
        return None
    matcher, _ = entry
    return matcher(url)


def extract_doi(url: str) -> str | None:
    """Extract a DOI from a doi.org URL or embedded DOI path segment."""
    parts = urlsplit(url.strip())
    host = (parts.hostname or "").lower().rstrip(".")
    if host in _DOI_HOSTS:
        candidate = parts.path.lstrip("/")
        m = _DOI_RE.match(candidate)
        if m:
            return m.group(1).rstrip(".,;)")
    m = _DOI_RE.search(parts.path)
    return m.group(1).rstrip(".,;)") if m else None


def _clean_text(text: str, limit: int) -> str:
    collapsed = " ".join(html.unescape(text or "").split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1] + "…"


async def _resolve_from_arxiv(
    arxiv_id: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> ArxivPaper:
    _ensure_default_resolvers()
    entry = _URL_RESOLVERS.get("arxiv")
    if entry is None:
        raise PaperResolutionError("No arXiv resolver is registered.")
    _, handler = entry
    return await handler(arxiv_id, http_client=http_client)


def _format_crossref_date(msg: dict[str, Any]) -> str:
    for key in ("published-print", "published-online", "issued", "created"):
        part_obj = msg.get(key)
        if isinstance(part_obj, dict):
            date_parts = part_obj.get("date-parts")
            if isinstance(date_parts, list) and date_parts and isinstance(date_parts[0], list):
                nums = [int(n) for n in date_parts[0] if isinstance(n, (int, float))]
                if len(nums) >= 3:
                    return f"{nums[0]:04d}-{nums[1]:02d}-{nums[2]:02d}"
                if len(nums) == 2:
                    return f"{nums[0]:04d}-{nums[1]:02d}"
                if len(nums) == 1:
                    return f"{nums[0]:04d}"
    return ""


async def _resolve_from_crossref(
    doi: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> ArxivPaper | None:
    api_url = f"https://api.crossref.org/works/{quote(doi, safe='')}"
    try:
        body, _ = await _safe_fetch(
            api_url,
            http_client=http_client,
            accept="application/json",
        )
        payload = json.loads(body)
    except (PaperResolutionError, json.JSONDecodeError):
        return None
    msg = payload.get("message")
    if not isinstance(msg, dict):
        return None

    titles = msg.get("title")
    raw_title = titles[0] if isinstance(titles, list) and titles else ""
    title = _clean_text(str(raw_title), 300)
    if not title:
        return None

    authors: list[str] = []
    for author in msg.get("author") or []:
        if not isinstance(author, dict):
            continue
        full = " ".join(
            part for part in (str(author.get("given") or "").strip(), str(author.get("family") or "").strip()) if part
        )
        if not full and author.get("name"):
            full = str(author["name"]).strip()
        if full:
            authors.append(_clean_text(full, 80))
        if len(authors) >= 6:
            break

    abstract_raw = str(msg.get("abstract") or "")
    abstract = _clean_text(_JATS_TAG_RE.sub(" ", abstract_raw), 500)
    container = msg.get("container-title")
    subjects = msg.get("subject")
    category = (
        str(container[0])
        if isinstance(container, list) and container
        else (str(subjects[0]) if isinstance(subjects, list) and subjects else "doi")
    )
    canonical_url = str(msg.get("URL") or f"https://doi.org/{doi}")
    return ArxivPaper(
        arxiv_id=f"doi:{doi}",
        title=title,
        authors=authors,
        published=_format_crossref_date(msg),
        primary_category=_clean_text(category, 64) or "doi",
        summary=abstract,
        key_constraint="",
        url=canonical_url,
        user_added=True,
    )


class _MetadataHTMLParser(HTMLParser):
    """Extract citation meta tags, <title>, and JSON-LD blocks from an HTML document."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, list[str]] = {}
        self.title_parts: list[str] = []
        self.jsonld_blocks: list[str] = []
        self._in_title = False
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if lower == "meta":
            key = (attr_map.get("name") or attr_map.get("property") or "").strip().lower()
            content = attr_map.get("content", "").strip()
            if key and content:
                self.meta.setdefault(key, []).append(content)
        elif lower == "title":
            self._in_title = True
        elif lower == "script":
            stype = attr_map.get("type", "").strip().lower()
            if stype == "application/ld+json":
                self._in_jsonld = True
                self._jsonld_buf = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "title":
            self._in_title = False
        elif lower == "script" and self._in_jsonld:
            self._in_jsonld = False
            block = "".join(self._jsonld_buf).strip()
            if block:
                self.jsonld_blocks.append(block)
            self._jsonld_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        elif self._in_jsonld:
            self._jsonld_buf.append(data)


def _extract_jsonld_article(blocks: list[str]) -> dict[str, Any]:
    """Return the first ScholarlyArticle/Article/Book JSON-LD object found, if any."""
    preferred = {"scholarlyarticle", "article", "book", "techreport", "report"}
    for raw in blocks:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        candidates = parsed if isinstance(parsed, list) else [parsed]
        expanded: list[dict[str, Any]] = []
        for item in candidates:
            if isinstance(item, dict):
                if isinstance(item.get("@graph"), list):
                    expanded.extend(g for g in item["@graph"] if isinstance(g, dict))
                else:
                    expanded.append(item)
        for obj in expanded:
            t = obj.get("@type")
            types = {str(t).lower()} if isinstance(t, str) else {str(x).lower() for x in (t or [])}
            if types & preferred:
                return obj
    return {}


def _extract_html_paper_metadata(html_text: str, final_url: str) -> tuple[ArxivPaper, str | None, str | None]:
    """Parse HTML `<meta>` / JSON-LD into `(ArxivPaper, discovered_arxiv_id, discovered_doi)`."""
    parser = _MetadataHTMLParser()
    parser.feed(html_text)
    parser.close()

    meta = parser.meta
    ld = _extract_jsonld_article(parser.jsonld_blocks)

    def _first(*keys: str) -> str:
        for k in keys:
            vals = meta.get(k)
            if vals:
                return vals[0]
        return ""

    raw_title = (
        _first("citation_title", "dc.title", "dcterms.title", "og:title", "twitter:title")
        or str(ld.get("headline") or ld.get("name") or "")
        or "".join(parser.title_parts)
    )
    title = _clean_text(raw_title, 300)
    if not title:
        raise PaperResolutionError("Could not extract paper title from this URL.")

    authors = [
        _clean_text(a, 80)
        for a in (meta.get("citation_author") or meta.get("dc.creator") or meta.get("author") or [])
        if a.strip()
    ]
    if not authors and ld.get("author"):
        ld_authors = ld["author"] if isinstance(ld["author"], list) else [ld["author"]]
        for item in ld_authors:
            if isinstance(item, dict) and item.get("name"):
                authors.append(_clean_text(str(item["name"]), 80))
            elif isinstance(item, str) and item.strip():
                authors.append(_clean_text(item, 80))
    authors = authors[:6]

    raw_date = _first(
        "citation_publication_date",
        "citation_date",
        "citation_online_date",
        "dc.date",
        "dcterms.issued",
        "article:published_time",
    ) or str(ld.get("datePublished") or "")
    published = _clean_text(raw_date.replace("/", "-"), 10)

    raw_summary = (
        _first("citation_abstract", "dc.description", "dcterms.abstract", "og:description", "description")
        or str(ld.get("description") or "")
    )
    summary = _clean_text(_JATS_TAG_RE.sub(" ", raw_summary), 500)

    discovered_arxiv = _first("citation_arxiv_id") or None
    discovered_doi = _first("citation_doi", "dc.identifier") or None
    if discovered_doi:
        m = _DOI_RE.search(discovered_doi)
        discovered_doi = m.group(1).rstrip(".,;)") if m else None

    journal = _first("citation_journal_title", "citation_conference_title", "og:site_name")
    host = (urlsplit(final_url).hostname or "reference").lower().removeprefix("www.")
    ref_code = (
        discovered_arxiv
        or (f"doi:{discovered_doi}" if discovered_doi else host)
    )
    paper = ArxivPaper(
        arxiv_id=ref_code,
        title=title,
        authors=authors,
        published=published,
        primary_category=_clean_text(journal, 64) or "reference",
        summary=summary,
        key_constraint="",
        url=final_url,
        user_added=True,
    )
    return paper, discovered_arxiv, discovered_doi


async def resolve_paper_from_url(
    url: str,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> ArxivPaper:
    """Resolve paper metadata from registered domain URL resolvers, DOI, or general academic pages."""
    _ensure_default_resolvers()
    cleaned = validate_public_reference_url(url)

    for _name, (matcher, handler) in list(_URL_RESOLVERS.items()):
        matched_id = matcher(cleaned)
        if matched_id:
            return await handler(matched_id, http_client=http_client)

    doi = extract_doi(cleaned)
    if doi:
        crossref_paper = await _resolve_from_crossref(doi, http_client=http_client)
        if crossref_paper is not None:
            return crossref_paper

    body, final_url = await _safe_fetch(cleaned, http_client=http_client)
    # Redirect might have landed on a domain-registered host (e.g., arXiv)
    for _name, (matcher, handler) in list(_URL_RESOLVERS.items()):
        final_id = matcher(final_url)
        if final_id:
            return await handler(final_id, http_client=http_client)

    paper, html_arxiv, html_doi = _extract_html_paper_metadata(body, final_url)
    if html_arxiv and "arxiv" in _URL_RESOLVERS:
        try:
            return await _resolve_from_arxiv(html_arxiv, http_client=http_client)
        except PaperResolutionError:
            pass
    if html_doi and (not paper.summary or not paper.authors):
        enriched = await _resolve_from_crossref(html_doi, http_client=http_client)
        if enriched is not None:
            return ArxivPaper(
                arxiv_id=enriched.arxiv_id,
                title=paper.title or enriched.title,
                authors=paper.authors or enriched.authors,
                published=paper.published or enriched.published,
                primary_category=paper.primary_category if paper.primary_category != "reference" else enriched.primary_category,
                summary=paper.summary or enriched.summary,
                key_constraint="",
                url=paper.url,
                user_added=True,
            )
    return paper
