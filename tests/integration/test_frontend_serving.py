"""Integration tests: the ASGI app serves vendored assets and sends security headers."""

from __future__ import annotations

import httpx
import pytest

from backend.app import app


@pytest.mark.asyncio
@pytest.mark.integration
async def test_server_serves_vendored_katex_assets() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        for rel in ("katex.min.js", "auto-render.min.js", "katex.min.css", "fonts/KaTeX_Main-Regular.woff2"):
            resp = await client.get(f"/static/vendor/katex/{rel}")
            assert resp.status_code == 200, rel
            assert len(resp.content) > 1000, rel


@pytest.mark.asyncio
@pytest.mark.integration
async def test_security_headers_on_ui_and_api_responses() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        index = await client.get("/")
        main_script = await client.get("/static/js/main.js")
        sse_script = await client.get("/static/js/sse.js")
        health = await client.get("/api/provers")
        docs = await client.get("/docs")

    for resp in (index, main_script, sse_script):
        assert resp.status_code == 200
        csp = resp.headers["content-security-policy"]
        assert "script-src 'self'" in csp and "unsafe-inline" not in csp.split("style-src")[0]
        assert "object-src 'none'" in csp and "frame-ancestors 'none'" in csp
        assert "http" not in csp
    for resp in (index, main_script, sse_script, health, docs):
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["referrer-policy"] == "no-referrer"
    assert "content-security-policy" not in docs.headers  # Swagger UI needs a CDN + inline script
    assert "content-security-policy" not in health.headers


@pytest.mark.asyncio
@pytest.mark.integration
async def test_api_responses_are_not_cacheable_but_static_assets_are_untouched() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        ok = await client.get("/api/provers")
        auth_status = await client.get("/api/auth/status")
        index = await client.get("/")

    assert ok.headers["cache-control"] == "no-store"
    assert auth_status.headers["cache-control"] == "no-store"
    assert "no-store" not in index.headers.get("cache-control", "")


@pytest.mark.asyncio
@pytest.mark.integration
async def test_domain_module_and_state_module_are_served_with_valid_import() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        domain_mod = await client.get("/static/domain/domain_physics.js")
        state_mod = await client.get("/static/js/state.js")

    assert domain_mod.status_code == 200
    assert state_mod.status_code == 200
    assert '"/static/js/state.js"' in domain_mod.text
    assert '"./state.js"' not in domain_mod.text
