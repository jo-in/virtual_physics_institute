"""Static checks for Wave 4 P1 frontend fixes (P1-36 and P1-37)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[2] / "static"
JS_DIR = STATIC / "js"


@pytest.mark.static
def test_p1_36_incomplete_report_resume_button_uses_distinct_attribute() -> None:
    report_js = (JS_DIR / "report.js").read_text(encoding="utf-8")
    main_js = (JS_DIR / "main.js").read_text(encoding="utf-8")
    assert 'data-resume-active-session="1"' in report_js
    assert 'data-resume-session="1"' not in report_js
    assert 'closest("[data-resume-active-session]")' in main_js


@pytest.mark.static
def test_p1_36_auth_controls_reinit_after_login_and_toggle_admin_visibility() -> None:
    api_js = (JS_DIR / "api.js").read_text(encoding="utf-8")
    assert "await initAuthControls();" in api_js
    assert 'el.classList.toggle("hidden", !state.isAdmin);' in api_js
    assert 'if (!btn.dataset.bound)' in api_js


@pytest.mark.static
def test_p1_36_step_next_phase_hydrates_and_sse_guards_failed_sessions() -> None:
    main_js = (JS_DIR / "main.js").read_text(encoding="utf-8")
    sse_js = (JS_DIR / "sse.js").read_text(encoding="utf-8")

    step_match = re.search(r"async function stepNextPhase\(\)[\s\S]*?\n\}", main_js)
    assert step_match is not None
    step_body = step_match.group(0)
    assert "hydrateUIFromSnapshot(snap, false);" in step_body
    assert "connectSSE(state.sessionId" in step_body

    load_latest = re.search(
        r"async function loadLatestSessionForActiveProject\(seq\)[\s\S]*?\n\}", main_js
    )
    assert load_latest is not None
    assert "connectSSE(latest.session_id, snap.last_event_seq || 0);" in load_latest.group(0)
    assert 'snap.phase !== "completed" && !snap.failure_reason' in load_latest.group(0)

    assert 'if (state.phase === "completed" || state.failureReason)' in sse_js


@pytest.mark.static
def test_p1_37_hydrate_start_session_escaping_markdown_and_css() -> None:
    main_js = (JS_DIR / "main.js").read_text(encoding="utf-8")
    chalkboard_js = (JS_DIR / "chalkboard.js").read_text(encoding="utf-8")
    report_js = (JS_DIR / "report.js").read_text(encoding="utf-8")
    state_js = (JS_DIR / "state.js").read_text(encoding="utf-8")
    styles_css = (STATIC / "styles.css").read_text(encoding="utf-8")
    index_html = (STATIC / "index.html").read_text(encoding="utf-8")

    # hydrateUIFromSnapshot preserves scratchpadSteps on same-session hydrate and populates title/raw_average
    assert "const isSameSession = state.sessionId === snap.session_id;" in main_js
    assert "if (!isSameSession) {" in main_js
    assert "title: p.title || \"\"," in main_js
    assert "p.referee_gate_penalty || 0" in main_js

    # startNewSession resets UI only after POST /api/sessions succeeds
    start_fn = re.search(r"async function startNewSession\(\)[\s\S]*?\nfunction resetSessionUI", main_js)
    assert start_fn is not None
    start_body = start_fn.group(0)
    assert start_body.index("if (!resp.ok)") < start_body.index("resetSessionUI(budgetPerAgent)")

    # Defense-in-depth HTML escaping
    assert 'id="ovr-prov-${escapeHtml(prof.agent_id)}"' in chalkboard_js
    assert 'id="ovr-model-${escapeHtml(prof.agent_id)}"' in chalkboard_js
    assert 'id="ovr-base-${escapeHtml(prof.agent_id)}"' in chalkboard_js
    assert "${escapeHtml(formatZoneName(ag.current_zone))}" in chalkboard_js
    assert "[${escapeHtml(c.severity)} · Step ${escapeHtml(c.target_step_number)}]" in chalkboard_js
    assert "status-${escapeHtml(r.sympy_status)}" in chalkboard_js
    assert "status-${escapeHtml(c.status)}" in report_js

    # Undefined --accent-dim replaced with --accent-soft
    assert "--accent-dim" not in chalkboard_js
    assert "--accent-dim" not in state_js

    # formatInlineMd protects inline $...$ spans and appendFeedItem caps DOM nodes
    assert "VPIINLINE" in state_js
    assert "MAX_FEED_ITEMS" in state_js

    # CSS & HTML fixes
    assert 'input[type="url"]' in styles_css
    assert ".error-banner {" in styles_css
    assert '[data-theme="light"] .error-banner' in styles_css
    assert "#fca5a5" not in index_html
    assert "var(--border-color)" not in index_html
