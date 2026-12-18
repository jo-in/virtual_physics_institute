"""Unit tests: client IP resolution used as the rate-limit key."""

from __future__ import annotations

import pytest

from backend import security


@pytest.mark.unit
def test_extract_client_ip_ignores_client_supplied_forwarded_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rotating left-hand X-Forwarded-For entries must not change the rate-limit key."""
    from starlette.requests import Request

    def _req(xff: str) -> Request:
        return Request(
            {
                "type": "http",
                "headers": [(b"x-forwarded-for", xff.encode())],
                "client": ("172.18.0.2", 1234),
            }
        )

    monkeypatch.setenv("VPI_TRUST_PROXY_HEADERS", "1")
    assert security.extract_client_ip(_req("1.1.1.1, 203.0.113.7")) == "203.0.113.7"
    assert security.extract_client_ip(_req("2.2.2.2, 203.0.113.7")) == "203.0.113.7"
    assert security.extract_client_ip(_req("203.0.113.7")) == "203.0.113.7"

    monkeypatch.setenv("VPI_TRUST_PROXY_HEADERS", "0")
    assert security.extract_client_ip(_req("1.1.1.1, 203.0.113.7")) == "172.18.0.2"
