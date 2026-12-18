"""Unit tests: ``Last-Event-ID`` header parsing for SSE replay."""

from __future__ import annotations

import pytest

from backend.app import _parse_last_event_id


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 0),
        ("", 0),
        ("7", 7),
        ("0", 0),
        ("-1", 0),
        ("1.5", 0),
        ("abc", 0),
        (" 3", 0),
        ("١٢", 0),  # non-ASCII digits are not accepted
        ("9" * 13, 0),
    ],
)
def test_parse_last_event_id_ignores_invalid_values(raw: str | None, expected: int) -> None:
    assert _parse_last_event_id(raw) == expected
