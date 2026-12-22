"""Unit tests for URL-based paper metadata resolution and SSRF protections."""

from __future__ import annotations

import json
import socket

import httpx
import pytest

from backend.paper_resolver import (
    PaperResolutionError,
    extract_arxiv_id,
    extract_doi,
    resolve_paper_from_url,
    validate_public_reference_url,
)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://arxiv.org/abs/2506.14182", "2506.14182"),
        ("https://arxiv.org/pdf/2506.14182v2.pdf", "2506.14182v2"),
        ("https://ar5iv.labs.arxiv.org/html/hep-th/9503163", "hep-th/9503163"),
        ("https://example.com/abs/2506.14182", None),
    ],
)
def test_extract_arxiv_id(url: str, expected: str | None) -> None:
    assert extract_arxiv_id(url) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://doi.org/10.1103/PhysRevLett.123.456789", "10.1103/PhysRevLett.123.456789"),
        ("https://journals.aps.org/prl/abstract/10.1103/PhysRevLett.123.456789", "10.1103/PhysRevLett.123.456789"),
        ("https://example.com/paper", None),
    ],
)
def test_extract_doi(url: str, expected: str | None) -> None:
    assert extract_doi(url) == expected


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "ftp://arxiv.org/abs/2506.14182",
        "http://127.0.0.1:8090/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "https://localhost/paper",
        "https://user:pass@arxiv.org/abs/2506.14182",
        "https://internal.local/paper",
    ],
)
def test_validate_public_reference_url_rejects_unsafe_urls(bad_url: str) -> None:
    with pytest.raises(PaperResolutionError):
        validate_public_reference_url(bad_url)


def _mock_public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_getaddrinfo(_self, host, port, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr("asyncio.BaseEventLoop.getaddrinfo", _fake_getaddrinfo, raising=False)


@pytest.mark.unit
async def test_resolve_arxiv_url_parses_atom_feed(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)
    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <entry>
        <id>http://arxiv.org/abs/2506.14182v1</id>
        <published>2025-06-17T00:00:00Z</published>
        <title>DESI results and Dark Energy</title>
        <summary>Topological vacuum energy scaling rho_DE ~ H Lambda_QCD^3.</summary>
        <author><name>Ludovic Van Waerbeke</name></author>
        <author><name>Ariel Zhitnitsky</name></author>
        <arxiv:primary_category term="hep-ph" scheme="http://arxiv.org/schemas/atom"/>
      </entry>
    </feed>"""

    def handler(request: httpx.Request) -> httpx.Response:
        assert "export.arxiv.org" in str(request.url)
        return httpx.Response(200, text=atom_xml)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        paper = await resolve_paper_from_url("https://arxiv.org/abs/2506.14182", http_client=client)

    assert paper.arxiv_id == "2506.14182v1"
    assert paper.title == "DESI results and Dark Energy"
    assert paper.authors == ["Ludovic Van Waerbeke", "Ariel Zhitnitsky"]
    assert paper.published == "2025-06-17"
    assert paper.primary_category == "hep-ph"
    assert paper.user_added is True


@pytest.mark.unit
async def test_resolve_doi_url_uses_crossref_and_strips_jats(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_public_dns(monkeypatch)
    payload = {
        "message": {
            "title": ["Confining Flux Tubes in SU(N)"],
            "author": [{"given": "Emmy", "family": "Noether"}],
            "published-print": {"date-parts": [[2024, 5, 3]]},
            "abstract": "<jats:p>Exact <jats:italic>N</jats:italic>-ality scaling.</jats:p>",
            "container-title": ["Physical Review D"],
            "URL": "https://doi.org/10.1103/PhysRevD.100.010001",
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert "api.crossref.org/works/" in str(request.url)
        return httpx.Response(200, text=json.dumps(payload))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        paper = await resolve_paper_from_url(
            "https://doi.org/10.1103/PhysRevD.100.010001", http_client=client
        )

    assert paper.arxiv_id == "doi:10.1103/PhysRevD.100.010001"
    assert paper.title == "Confining Flux Tubes in SU(N)"
    assert paper.authors == ["Emmy Noether"]
    assert paper.published == "2024-05-03"
    assert paper.summary == "Exact N -ality scaling." or "Exact" in paper.summary
    assert "<jats:" not in paper.summary
    assert paper.primary_category == "Physical Review D"


@pytest.mark.unit
async def test_resolve_publisher_html_extracts_meta_and_blocks_private_redirect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_public_dns(monkeypatch)
    html_doc = """<!doctype html>
    <html><head>
      <meta name="citation_title" content="Holographic Islands and Page Curves" />
      <meta name="citation_author" content="Don Page" />
      <meta name="citation_author" content="Geoffrey Penington" />
      <meta name="citation_publication_date" content="2020/11/02" />
      <meta name="citation_abstract" content="Unitary radiation entropy from extremal surfaces." />
      <meta name="citation_journal_title" content="JHEP" />
    </head><body></body></html>"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html_doc)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        paper = await resolve_paper_from_url(
            "https://publisher.example.org/article/42", http_client=client
        )

    assert paper.title == "Holographic Islands and Page Curves"
    assert paper.authors == ["Don Page", "Geoffrey Penington"]
    assert paper.published == "2020-11-02"
    assert paper.primary_category == "JHEP"
    assert "Unitary radiation entropy" in paper.summary

    def redirect_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1:8090/admin"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(redirect_handler)) as client:
        with pytest.raises(PaperResolutionError):
            await resolve_paper_from_url("https://publisher.example.org/redir", http_client=client)
