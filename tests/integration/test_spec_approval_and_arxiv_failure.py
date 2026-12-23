"""Integration tests for Phase 0 spec approval (SPEC_VERIFIED vs SCRIPT_PASSED) and arXiv fetch failure."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from backend import app as app_module
from backend.app import app, set_persistence_store
from backend.arxiv_client import ArxivFetchResult
from backend.orchestrator import DeliberationSession
from backend.orchestrator.constraint_spec import ConstraintCheckSpec, PhysicsConstraintSpec
from backend.persistence import PersistenceStore
from backend.schemas import (
    ArxivPaper,
    DerivationStep,
    Proposal,
    VerificationArtifact,
)


def _sample_spec_dict() -> dict[str, Any]:
    return {
        "title": "Harmonic Oscillator Ground State",
        "target_quantity": "E_0",
        "target_variable": "RESULT_EXPR",
        "expected_symbols": ["omega"],
        "symbol_assumptions": {"omega": "positive=True"},
        "checks": [
            {
                "name": "positive_zero_point",
                "category": "positivity_causality",
                "description": "Ground-state energy equals omega / 2",
                "sympy_code": "assert sp.simplify(RESULT_EXPR - omega / 2) == 0",
                "required": True,
            }
        ],
    }


def _sample_proposal() -> Proposal:
    return Proposal(
        proposal_id="P1",
        title="Ground State Energy",
        author_id="theorist",
        author_name="Dr. Emmy Noether",
        physical_regime="1D QM",
        assumptions=["hbar = 1"],
        core_ansatz_latex=r"E_0 = \frac{1}{2}\omega",
        steps=[DerivationStep(step_number=1, statement="Zero point", latex=r"E_0 = \omega/2")],
        limiting_cases=["omega -> 0 => E_0 -> 0"],
        falsifiable_prediction="E_0 = omega/2",
        verification=VerificationArtifact(
            code=(
                "import sympy as sp\n"
                "omega = sp.Symbol('omega', positive=True)\n"
                "RESULT_EXPR = omega / 2\n"
                "assert sp.simplify(RESULT_EXPR.subs(omega, 2) - 1) == 0\n"
            ),
            status="VERIFIED",
            trust_level="SELF_VERIFIED",
        ),
    )


@pytest.mark.asyncio
@pytest.mark.integration
async def test_user_supplied_spec_grants_spec_verified_while_agent_draft_waits_for_approval(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    monkeypatch.delenv("VPI_OIDC_ISSUER", raising=False)
    prev_store = app_module.STORE
    store = PersistenceStore(f"sqlite:///{tmp_path / 'spec_approval.db'}")
    set_persistence_store(store, clear_cache=True)
    try:
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as c:
            # 1. User-supplied constraint_spec is marked approved_by_user=True automatically
            create_resp = await c.post(
                "/api/sessions",
                json={
                    "problem": "Derive 1D harmonic oscillator ground state energy",
                    "scenario_key": "custom",
                    "auto_run": False,
                    "constraint_spec": _sample_spec_dict(),
                },
            )
            assert create_resp.status_code == 200
            snap = create_resp.json()
            assert snap["constraint_spec"]["approved_by_user"] is True
            sid = snap["session_id"]
            sess = app_module.SESSIONS[sid]
            prop = _sample_proposal()
            sess.proposals.append(prop)
            await sess._apply_constraint_spec_check(prop)
            assert prop.verification.trust_level == "SPEC_VERIFIED"
            assert prop.verification.display_status == "VERIFIED"

            # 2. Agent-authored Phase 0 spec (approved_by_user=False) stays SCRIPT_PASSED until approved via API
            sess2 = DeliberationSession(
                problem="Derive 1D harmonic oscillator ground state energy",
                scenario_key="custom",
                constraint_spec=PhysicsConstraintSpec(
                    title="Agent Draft",
                    target_variable="RESULT_EXPR",
                    expected_symbols=["omega"],
                    symbol_assumptions={"omega": "positive=True"},
                    checks=[
                        ConstraintCheckSpec(
                            name="positive_zero_point",
                            category="positivity_causality",
                            sympy_code="assert sp.simplify(RESULT_EXPR - omega / 2) == 0",
                            required=True,
                        )
                    ],
                    approved_by_user=False,
                    authored_by="Dr. Emmy Noether",
                ),
                store=store,
                pace_seconds=0.0,
            )
            prop2 = _sample_proposal()
            sess2.proposals.append(prop2)
            await sess2._apply_constraint_spec_check(prop2)
            assert prop2.verification.trust_level == "SELF_VERIFIED"
            assert prop2.verification.display_status == "SCRIPT_PASSED"
            sess2._flush_persistence_sync()
            app_module.SESSIONS[sess2.session_id] = sess2

            approve_resp = await c.post(
                f"/api/sessions/{sess2.session_id}/constraint-spec/approve"
            )
            assert approve_resp.status_code == 200
            approved_snap = approve_resp.json()
            assert approved_snap["constraint_spec"]["approved_by_user"] is True
            assert prop2.verification.trust_level == "SPEC_VERIFIED"
            assert prop2.verification.display_status == "VERIFIED"
            assert any(e.event_type == "constraint_spec_approved" for e in sess2.events)
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_offline_arxiv_emits_failure_and_uses_no_qcd_papers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'arxiv_fail.db'}")
    try:
        proj = store.create_project(
            title="Quantum Hall Conductance",
            core_question="Derive quantized Hall conductance sigma_xy = nu e^2 / h.",
        )

        async def _offline_fetch_ex(
            problem: str, max_results: int = 4, **_kw: Any
        ) -> ArxivFetchResult:
            return ArxivFetchResult(papers=[], error="network error (ConnectError)")

        monkeypatch.setattr("backend.orchestrator.phases.fetch_arxiv_papers_ex", _offline_fetch_ex)

        # Case A: no pinned references -> papers stays empty (no QCD fallback!)
        s1 = DeliberationSession(
            problem="Derive quantized Hall conductance sigma_xy = nu e^2 / h.",
            scenario_key=proj.project_id,
            project_id=proj.project_id,
            store=store,
            pace_seconds=0.0,
        )
        await s1.advance_one_phase()
        assert s1.papers == []
        assert s1.arxiv_fetch_error == "network error (ConnectError)"
        assert s1.snapshot()["arxiv_fetch_error"] == "network error (ConnectError)"
        assert any(e.event_type == "arxiv_fetch_failed" for e in s1.events)

        # Case B: user-pinned reference is preserved even when live arXiv fails
        pinned = store.upsert_project_reference(
            proj.project_id,
            ArxivPaper(
                arxiv_id="2501.12345",
                title="Topological Hall Quantization",
                authors=["K. von Klitzing"],
                published="2025-01-01",
                primary_category="cond-mat.mes-hall",
                summary="Hall conductance quantization.",
                url="https://arxiv.org/abs/2501.12345",
                user_added=True,
            ),
        )
        s2 = DeliberationSession(
            problem="Derive quantized Hall conductance sigma_xy = nu e^2 / h.",
            scenario_key=proj.project_id,
            project_id=proj.project_id,
            store=store,
            pace_seconds=0.0,
        )
        await s2.advance_one_phase()
        assert [p.arxiv_id for p in s2.papers] == [pinned.arxiv_id]
        assert s2.arxiv_fetch_error == "network error (ConnectError)"
    finally:
        store.close()
