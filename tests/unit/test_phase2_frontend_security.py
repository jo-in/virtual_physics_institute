"""Phase 2 frontend security & state hydration tests: avatar_color validation, HTML escaping, and deduplication."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.schemas import CreateResearcherRequest

JS_DIR = Path(__file__).resolve().parents[2] / "static" / "js"


def _make_researcher_payload(**overrides: str) -> dict[str, str]:
    base = {
        "agent_id": "custom_physicist",
        "name": "Ada Lovelace",
        "role_title": "Theoretical Physicist",
        "specialty": "Analytical mechanics",
        "initials": "AL",
    }
    base.update(overrides)
    return base


@pytest.mark.unit
@pytest.mark.parametrize("bad_color", ['"><img src=x>', "red", "#12345"])
def test_create_researcher_rejects_invalid_avatar_color(bad_color: str) -> None:
    with pytest.raises(ValidationError):
        CreateResearcherRequest(**_make_researcher_payload(avatar_color=bad_color))


@pytest.mark.unit
def test_create_researcher_accepts_valid_hex_avatar_color() -> None:
    req = CreateResearcherRequest(**_make_researcher_payload(avatar_color="#60a5fa"))
    assert req.avatar_color == "#60a5fa"


@pytest.mark.static
def test_avatar_color_is_html_escaped_in_map_and_chalkboard() -> None:
    map_js = (JS_DIR / "map.js").read_text()
    chalkboard_js = (JS_DIR / "chalkboard.js").read_text()

    assert "style=\"background:${escapeHtml(ag.profile.avatar_color)}\"" in map_js
    assert "style=\"background:${escapeHtml(p.avatar_color)}\"" in map_js
    assert "style=\"background:${escapeHtml(prof.avatar_color)}\"" in chalkboard_js

    for name, src in (("map.js", map_js), ("chalkboard.js", chalkboard_js)):
        raw = re.findall(r"background:\$\{(?!escapeHtml\()[^}]*avatar_color[^}]*\}", src)
        assert raw == [], f"unescaped avatar_color in {name}: {raw}"


@pytest.mark.static
def test_hydrate_ui_from_snapshot_resets_state_agents() -> None:
    main_js = (JS_DIR / "main.js").read_text()
    match = re.search(
        r"function hydrateUIFromSnapshot\b[\s\S]*?state\.agents\s*=\s*\{\}\s*;\s*\n\s*\(snap\.agents\s*\|\|\s*\[\]\)\.forEach",
        main_js,
    )
    assert match is not None, "hydrateUIFromSnapshot must reset state.agents = {} before iterating snap.agents"


@pytest.mark.static
def test_sse_dedupes_critiques_by_critique_id() -> None:
    sse_js = (JS_DIR / "sse.js").read_text()
    assert "!state.critiques.some((c) => c.critique_id === p.critique.critique_id)" in sse_js
    assert "state.critiques.push(p.critique);" in sse_js
