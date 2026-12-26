"""Static checks on frontend sources: vendored KaTeX integrity, no inline handlers/scripts, escaped LaTeX."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[2] / "static"
JS_DIR = STATIC / "js"
EXPECTED_JS_MODULES = {
    "api.js",
    "chalkboard.js",
    "domain_physics.js",
    "main.js",
    "map.js",
    "mcts.js",
    "report.js",
    "sse.js",
    "state.js",
}

KATEX = STATIC / "vendor" / "katex"


# SHA-384 of the vendored katex@0.19.1 files (see static/vendor/katex/VENDORED.txt). Update together
# with a deliberate version bump; a mismatch means the vendored code was modified.
KATEX_SHA384 = {
    "katex.min.css": "5b01ad682eb2c021f103972cb698ffdfec4866f4decfc76ad8870141a5d191e9c767b15556ad5944eb544707dbb53946",
    "katex.min.js": "6b5590763463d7ada2d79f4e62ad38d57e88e0af0d7a792b234f4b94f9a21e0d1839bec247ec093ab697c0af5a6e99c4",
    "auto-render.min.js": "6e3c863df6e28fcfcd0ca26148664d3ff92141582d1d41397b18e6e18765968e3617022062c74b3b69571a64417f9333",
}


INLINE_HANDLER = re.compile(r"""[\s"'`]on[a-z]+\s*=\s*["'\\]""", re.IGNORECASE)


def _frontend_js_files() -> list[Path]:
    return sorted(JS_DIR.glob("*.js"))


@pytest.mark.static
def test_index_html_loads_no_third_party_assets() -> None:
    html = (STATIC / "index.html").read_text()
    external = re.findall(
        r"""<(?:script|link|img|iframe)\b[^>]*\b(?:src|href)\s*=\s*["'](?:https?:)?//[^"']+""", html
    )
    assert external == []
    assert "/static/vendor/katex/katex.min.js" in html
    assert "/static/vendor/katex/auto-render.min.js" in html
    assert "/static/vendor/katex/katex.min.css" in html
    assert '<script type="module" src="/static/js/main.js"></script>' in html


@pytest.mark.static
def test_frontend_es_modules_layout() -> None:
    found = {p.name for p in _frontend_js_files()}
    assert found == EXPECTED_JS_MODULES
    assert not (STATIC / "app.js").exists()


@pytest.mark.parametrize("name,expected", sorted(KATEX_SHA384.items()))
@pytest.mark.static
def test_vendored_katex_files_are_unmodified(name: str, expected: str) -> None:
    digest = hashlib.sha384((KATEX / name).read_bytes()).hexdigest()
    assert digest == expected


@pytest.mark.static
def test_vendored_katex_ships_license_and_every_woff2_font_the_css_requests() -> None:
    assert "MIT" in (KATEX / "LICENSE").read_text()
    css = (KATEX / "katex.min.css").read_text()
    fonts = set(re.findall(r"url\((fonts/[^)]+\.woff2)\)", css))
    assert fonts, "expected woff2 font references in katex.min.css"
    missing = [f for f in fonts if not (KATEX / f).is_file()]
    assert missing == []


@pytest.mark.static
def test_no_inline_event_handlers_in_frontend() -> None:
    targets = [STATIC / "index.html", STATIC / "theme-init.js", *_frontend_js_files()]
    for path in targets:
        offenders = INLINE_HANDLER.findall(path.read_text())
        assert offenders == [], f"inline event handler in {path.name}: {offenders}"


@pytest.mark.static
def test_dynamic_buttons_use_data_attributes_with_delegated_listener() -> None:
    all_js = "\n".join(p.read_text() for p in _frontend_js_files())
    assert 'data-resume-session="${escapeHtml(s.session_id)}"' in all_js
    assert 'data-select-node="${escapeHtml(' in all_js
    assert 'closest("[data-resume-session]")' in all_js
    assert 'closest("[data-select-node]")' in all_js


@pytest.mark.static
def test_index_html_has_no_inline_script() -> None:
    html = (STATIC / "index.html").read_text()
    inline = [m for m in re.findall(r"<script\b([^>]*)>", html) if "src=" not in m]
    assert inline == []
    assert (STATIC / "theme-init.js").is_file()


@pytest.mark.static
def test_every_latex_interpolation_is_html_escaped() -> None:
    """LLM-supplied LaTeX goes through innerHTML before KaTeX runs, so it must be escaped first."""
    all_js = "\n".join(p.read_text() for p in _frontend_js_files())
    interpolations = re.findall(r"\$\$\$\{([^}]*)\}\$\$", all_js)
    assert len(interpolations) >= 4
    assert [i for i in interpolations if not i.startswith("escapeHtml(")] == []
    assert 'href="${escapeHtml(safeHttpUrl(p.url))}"' in all_js


@pytest.mark.static
def test_sse_client_dedupes_by_seq_and_stops_reconnecting_after_terminal_event() -> None:
    js = (JS_DIR / "sse.js").read_text()
    assert "if (ev.seq <= state.lastEventSeq) return;" in js
    assert "state.lastEventSeq = ev.seq;" in js
    assert 'ev.event_type === "session_failed"' in js and "es.close();" in js
    assert 'ev.event_type === "safety_gate_blocked"' in js
    assert 'case "safety_gate_blocked":' in js


@pytest.mark.static
def test_core_ui_controls_and_sse_handlers_wired() -> None:
    html = (STATIC / "index.html").read_text()
    main_js = (JS_DIR / "main.js").read_text()
    sse_js = (JS_DIR / "sse.js").read_text()
    chalkboard_js = (JS_DIR / "chalkboard.js").read_text()
    state_js = (JS_DIR / "state.js").read_text()

    assert 'value="reasoning_tiered"' in html
    for elem_id in (
        "budget-policy-select",
        "derivation-mode-select",
        "scratchpad-turns-input",
        "phase0-spec-toggle",
        "triangulation-toggle",
        "skip-ste100-toggle",
        "constraint-spec-panel",
        "triangulation-panel",
        "lemma-graph-panel",
        "scratchpad-console",
    ):
        assert f'id="{elem_id}"' in html, f"missing #{elem_id} in static/index.html"

    for payload_key in (
        "budget_policy",
        "derivation_mode",
        "max_scratchpad_turns",
        "enable_phase0_spec",
        "enable_triangulation",
        "skip_ste100",
    ):
        assert payload_key in main_js, f"missing {payload_key} in static/js/main.js"

    for ev_name in (
        "constraint_spec_frozen",
        "triangulation_completed",
        "lemma_graph_planned",
        "lemma_verified",
        "scratchpad_executed",
        "adversarial_verification_completed",
        "constraint_spec_approved",
    ):
        assert f'case "{ev_name}"' in sse_js, f"missing SSE handler for {ev_name}"

    assert '"/api/domain/manifest"' in main_js
    assert "applyDomainManifest" in state_js
    assert 'data-phase="spec_formalization"' in html
    assert '"spec_formalization"' in state_js
    assert 'id="delete-project-dialog"' in html
    assert 'id="delete-project-cascade-toggle"' in html
    assert 'id="btn-confirm-delete-project"' in html
    assert 'id="test-connection-btn"' in html
    assert 'id="test-connection-status"' in html
    assert '"/api/llm/test"' in main_js
    assert 'data-approve-spec="1"' in chalkboard_js
    assert 'closest("[data-approve-spec]")' in main_js
    assert "SCRIPT PASSED" in chalkboard_js
    assert "SPEC_VERIFIED" in chalkboard_js
    assert "data-delete-project=" in state_js
    assert 'closest("[data-delete-project]")' in main_js


@pytest.mark.static
def test_physics_domain_ui_controls_and_module_wired() -> None:
    main_js = (JS_DIR / "main.js").read_text()
    sse_js = (JS_DIR / "sse.js").read_text()
    chalkboard_js = (JS_DIR / "chalkboard.js").read_text()
    physics_js = (JS_DIR / "domain_physics.js").read_text()

    assert 'export const DOMAIN_ID = "physics";' in physics_js
    assert "export function initDomainModule(" in physics_js
    assert '"/static/js/state.js"' in physics_js
    assert '"./state.js"' not in physics_js
    assert "data-inspect-extraction=" in chalkboard_js
    assert "data-extract-latex=" in chalkboard_js
    assert 'closest("[data-inspect-extraction]")' in main_js
    assert 'closest("[data-extract-latex]")' in main_js
    assert 'case "arxiv_fetch_failed"' in sse_js
