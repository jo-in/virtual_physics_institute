"""Unit tests: the arXiv Atom response is remote input, so hostile XML must be refused before parsing."""

from __future__ import annotations

import httpx
import pytest

from backend import arxiv_client
from backend.arxiv_client import _parse_atom

_FEED = '<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/1</id></entry></feed>'


@pytest.mark.unit
def test_well_formed_feed_is_parsed() -> None:
    root = _parse_atom(_FEED)
    assert root.tag.endswith("feed")


@pytest.mark.unit
@pytest.mark.parametrize(
    "payload",
    [
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaa">]><feed>&a;</feed>',
        '<!doctype feed><feed/>',
        '<feed><!ENTITY x "y"></feed>',
    ],
)
def test_dtd_and_entity_declarations_are_rejected(payload: str) -> None:
    with pytest.raises(ValueError, match="DTD/entity"):
        _parse_atom(payload)


@pytest.mark.unit
def test_oversized_response_is_rejected() -> None:
    with pytest.raises(ValueError, match="too large"):
        _parse_atom("<feed>" + "a" * arxiv_client._MAX_ATOM_BYTES + "</feed>")


@pytest.mark.unit
async def test_redirects_are_not_followed() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location": "https://evil.example/feed"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        papers = await arxiv_client.fetch_arxiv_papers("black hole page curve", http_client=client)

    assert seen == ["export.arxiv.org"]
    assert papers == arxiv_client._select_fallback("black hole page curve")[:4]

