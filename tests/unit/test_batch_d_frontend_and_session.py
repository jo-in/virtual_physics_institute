"""Targeted regression tests for Batch D frontend reliability & multi-domain UI (#41, #65, #75)."""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest
from agentic_science_core import app as core_app
from agentic_science_core.orchestrator import DeliberationSession
from agentic_science_core.schemas import LLMConfig, PhaseId
from agentic_science_core.security import Principal
from vpi_physics.plugin import PhysicsDomainPlugin

ROOT = Path(__file__).resolve().parents[2]
STATIC_JS = ROOT / "static" / "js"
CORE_STATIC_JS = ROOT / "packages" / "agentic-science-core" / "src" / "agentic_science_core" / "static" / "js"
BIO_JS = ROOT / "packages" / "vibe-bio" / "src" / "vibe_bio" / "static" / "domain_bio.js"


# ---------------------------------------------------------------------------
# Issue #41: is_running in snapshot, loadPresets guard, stepNextPhase recovery,
# resumeActiveSession seq/double-submit, SSE closed & convergence_status sync
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.unit
async def test_issue41_session_snapshot_exposes_is_running() -> None:
    plugin = PhysicsDomainPlugin()
    session = DeliberationSession(
        problem="Compute 1D harmonic oscillator ground state energy.",
        scenario_key="custom",
        budget_per_agent=6,
        max_generations=1,
        search_mode="standard",
        llm_config=LLMConfig(provider="benchmark"),
        pace_seconds=0.0,
        domain_plugin=plugin,
    )
    principal = Principal(user_id="tester", role="admin")

    assert session.snapshot()["is_running"] is False
    assert core_app._snapshot_for_principal(session, principal)["is_running"] is False

    # While phase lock is held during an active phase, snapshot reports is_running=True.
    session.phase = PhaseId.FORMALIZE_VERIFY
    async with session._lock:
        assert session.snapshot()["is_running"] is True
        assert core_app._snapshot_for_principal(session, principal)["is_running"] is True

        # Failed, safety-blocked, or completed sessions are never reported as running.
        session.failure_reason = "boom"
        assert session.snapshot()["is_running"] is False
        session.failure_reason = None
        session.safety_blocked = True
        assert session.snapshot()["is_running"] is False
        session.safety_blocked = False
        session.phase = PhaseId.COMPLETED
        assert session.snapshot()["is_running"] is False

    # Active background task in SESSION_TASKS also marks _snapshot_for_principal is_running=True.
    session.phase = PhaseId.GROUNDING_BRAINSTORM
    gate = asyncio.Event()
    task = asyncio.create_task(gate.wait())
    core_app.SESSION_TASKS[session.session_id] = task
    try:
        assert core_app._snapshot_for_principal(session, principal)["is_running"] is True
    finally:
        core_app.SESSION_TASKS.pop(session.session_id, None)
        gate.set()
        await task


@pytest.mark.static
def test_issue41_frontend_presets_recovery_and_sse_sync() -> None:
    main_js = (STATIC_JS / "main.js").read_text(encoding="utf-8")
    sse_js = (STATIC_JS / "sse.js").read_text(encoding="utf-8")

    # 1. loadPresets guards !resp.ok, researcher CRUD calls refreshRosterOnly(), and
    # saveModelMatrixToStorage is imported from ./chalkboard.js
    chalkboard_import = re.search(r'import\s*\{[\s\S]*?\}\s*from\s*"\./chalkboard\.js";', main_js)
    assert chalkboard_import is not None
    assert "saveModelMatrixToStorage" in chalkboard_import.group(0)
    load_presets_match = re.search(r"async function loadPresets\(\)\s*\{[\s\S]*?\n\}", main_js)
    assert load_presets_match is not None
    assert "if (!resp.ok) return;" in load_presets_match.group(0)
    assert "async function refreshRosterOnly()" in main_js
    assert main_js.count("await refreshRosterOnly();") >= 3

    # 2. stepNextPhase re-fetches snapshot, preserves running state on 409, and enables recovery on failure
    step_match = re.search(r"async function stepNextPhase\(\)\s*\{[\s\S]*?\n\}", main_js)
    assert step_match is not None
    step_body = step_match.group(0)
    assert "fetch(`/api/sessions/${encodeURIComponent(targetSessionId)}`)" in step_body
    assert "if (!snap.is_running && !snap.failure_reason && !snap.safety_blocked)" in step_body
    assert "updateRecoveryControls(false);" in step_body
    assert "failedPhase: state.phase" in step_body

    # 3. resumeActiveSession disables resume buttons, guards double-submit, and uses Math.max for seq
    resume_match = re.search(r"async function resumeActiveSession\(\)\s*\{[\s\S]*?\n\}", main_js)
    assert resume_match is not None
    resume_body = resume_match.group(0)
    assert "resumingActiveSession" in resume_body
    assert "resumeBtn.disabled = true" in resume_body
    assert "Math.max(Number(snap.last_event_seq || 0), Number(state.lastEventSeq || 0))" in resume_body

    # 4. loadLatestSessionForActiveProject uses snap.is_running
    latest_match = re.search(r"async function loadLatestSessionForActiveProject\(seq\)\s*\{[\s\S]*?\n\}", main_js)
    assert latest_match is not None
    assert "hydrateUIFromSnapshot(snap, Boolean(snap.is_running));" in latest_match.group(0)

    # 5. sse.js closes on safetyBlocked, checks EventSource.CLOSED, uses specCheckCount for
    # frozen_checks fallback, and applies convergence_status on constraint_spec_approved
    assert "state.phase === \"completed\" || state.failureReason || state.safetyBlocked" in sse_js
    assert "es.readyState === EventSource.CLOSED" in sse_js
    assert "state.constraintSpec?.checks?.length || state.constraintSpec?.frozen_checks?.length || 0" in sse_js
    spec_approved_match = re.search(r'case "constraint_spec_approved":[\s\S]*?break;', sse_js)
    assert spec_approved_match is not None
    assert "p.convergence_status" in spec_approved_match.group(0)
    assert "state.convergenceStatus = p.convergence_status;" in spec_approved_match.group(0)
    assert "state.report.convergence_status = p.convergence_status;" in spec_approved_match.group(0)


# ---------------------------------------------------------------------------
# Issue #65: resetSessionUI stale DOM cleanup + MCTS empty reset + switchSeq guards
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_issue65_reset_session_ui_mcts_empty_reset_and_switch_seq_guards() -> None:
    main_js = (STATIC_JS / "main.js").read_text(encoding="utf-8")
    mcts_js = (STATIC_JS / "mcts.js").read_text(encoding="utf-8")

    # resetSessionUI clears MCTS, banner, and compressed preview containers
    reset_match = re.search(r"function resetSessionUI\(budgetPerAgent\)\s*\{[\s\S]*?\n\}", main_js)
    assert reset_match is not None
    reset_body = reset_match.group(0)
    for elem_id in (
        "speech-banner",
        "mcts-tree-container",
        "fork-parent-select",
        "mcts-status-note",
        "compressed-preview",
    ):
        assert elem_id in reset_body, f"resetSessionUI missing cleanup for #{elem_id}"
    assert "renderMctsTree();" in reset_body

    # renderMctsTree resets DOM when nodes.length === 0 instead of returning early
    mcts_match = re.search(r"export function renderMctsTree\(\)\s*\{[\s\S]*?container\.innerHTML =", mcts_js)
    assert mcts_match is not None
    assert "DEFAULT_FORK_PARENT_HTML" in mcts_js
    assert "DEFAULT_MCTS_EMPTY_HTML" in mcts_js

    # startNewSession, resumeActiveSession, and addReferencePaperByUrl all guard with switchSeq
    for fn_name in ("startNewSession", "resumeActiveSession", "addReferencePaperByUrl"):
        fn_match = re.search(rf"async function {fn_name}\(\)\s*\{{[\s\S]*?\n\}}", main_js)
        assert fn_match is not None, f"Could not find {fn_name} in main.js"
        fn_body = fn_match.group(0)
        assert "const seq = switchSeq;" in fn_body, f"{fn_name} must capture const seq = switchSeq"
        assert "seq !== switchSeq" in fn_body, f"{fn_name} must check seq !== switchSeq after awaits"


# ---------------------------------------------------------------------------
# Issue #75: chalkboard.js domain manifest/module hooks for VIBE
# ---------------------------------------------------------------------------


@pytest.mark.static
def test_issue75_chalkboard_domain_hooks_for_vibe_and_csp_safety() -> None:
    chalkboard_js = (STATIC_JS / "chalkboard.js").read_text(encoding="utf-8")
    bio_js = BIO_JS.read_text(encoding="utf-8")

    # Domain prover labels consulted instead of hardcoded physics-only lists
    assert "state.domainModule?.proverLabels" in chalkboard_js
    assert "getProverLabelMap()" in chalkboard_js
    assert "getLabPreviewProverEntries(" in chalkboard_js
    assert '[["sympy", "SymPy"]' not in chalkboard_js.replace("\n", "").replace(" ", "")

    # Phase 0 spec & DAG headings use domainManifest / domainModule hooks and format BioFrozenCheck objects
    assert "state.domainManifest?.report_section_headers?.spec" in chalkboard_js
    assert "fc.check_id" in chalkboard_js
    assert "fc.code_or_rule" in chalkboard_js
    assert "state.domainModule?.renderMechanismDagSvg" in chalkboard_js
    assert "state.domainModule?.renderEntityBadge" in chalkboard_js
    assert "p.domain_payload?.canonical_entities" in chalkboard_js

    # Bio literature extraction rendering & domain capability check
    assert "state.domainModule?.canExtractReference" in chalkboard_js
    assert "entry.quantitative_claims" in chalkboard_js
    assert "entry.extracted_entities" in chalkboard_js
    assert "entry.sections" in chalkboard_js
    assert "Extracted Biological Literature Grounding" in chalkboard_js

    # VIBE domain module exports and registers primaryProvers & canExtractReference
    assert "export const PRIMARY_PROVERS" in bio_js
    assert "export function canExtractReference" in bio_js
    assert "primaryProvers: PRIMARY_PROVERS" in bio_js
    assert "canExtractReference," in bio_js

    # Core and root static copies stay byte-for-byte identical
    for fname in ("chalkboard.js", "main.js", "mcts.js", "sse.js"):
        assert (STATIC_JS / fname).read_bytes() == (CORE_STATIC_JS / fname).read_bytes()
