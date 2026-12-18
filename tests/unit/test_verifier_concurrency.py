"""Unit tests for VPI_MAX_CONCURRENT_VERIFICATIONS parsing and clamping."""

from __future__ import annotations

import logging

import pytest

from backend import verifier


@pytest.mark.unit
def test_get_max_concurrent_verifications_defaults_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_MAX_CONCURRENT_VERIFICATIONS", raising=False)
    assert verifier.get_max_concurrent_verifications() == 4

    monkeypatch.setenv("VPI_MAX_CONCURRENT_VERIFICATIONS", "   ")
    assert verifier.get_max_concurrent_verifications() == 4


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1", 1),
        ("6", 6),
        (" 12 ", 12),
        ("0", 1),
        ("-5", 1),
    ],
)
def test_get_max_concurrent_verifications_parses_and_clamps(
    monkeypatch: pytest.MonkeyPatch, raw: str, expected: int
) -> None:
    monkeypatch.setenv("VPI_MAX_CONCURRENT_VERIFICATIONS", raw)
    assert verifier.get_max_concurrent_verifications() == expected


@pytest.mark.unit
def test_get_max_concurrent_verifications_invalid_logs_warning_and_falls_back(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("VPI_MAX_CONCURRENT_VERIFICATIONS", "not-an-int")
    with caplog.at_level(logging.WARNING, logger="backend.verifier"):
        assert verifier.get_max_concurrent_verifications() == 4
    assert any("VPI_MAX_CONCURRENT_VERIFICATIONS" in r.message for r in caplog.records)
