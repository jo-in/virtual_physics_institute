"""End-to-end tests: full multi-generation deliberations, the HTTP API flow, and persistence/restart hydration."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from backend import app as app_module
from backend.app import SESSIONS, app, set_persistence_store
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.schemas import PhaseId


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario_key,budget_b",
    [
        ("qcd_k_string", 25),
        ("black_hole_page_curve", 25),
        ("qcd_vacuum_dark_energy", 25),
        ("qcd_k_string", 4),  # Tight minimum quota edge-case
    ],
)
@pytest.mark.e2e
async def test_full_multigeneration_deliberation_and_dual_report(
    scenario_key: str,
    budget_b: int,
) -> None:
    session = DeliberationSession(
        problem=f"Test deliberation for {scenario_key}",
        scenario_key=scenario_key,
        budget_per_agent=budget_b,
        max_generations=2,
        pace_seconds=0.0,
    )
    await session.run_all()

    assert session.phase == PhaseId.COMPLETED
    assert session.report is not None

    # 1. Hard equal quota invariant: 0 <= used <= B for all 6 agents
    snap = session.budget.snapshot()
    assert len(snap) == 6
    for aid, stats in snap.items():
        assert stats["max"] == budget_b
        assert 0 <= stats["used"] <= budget_b, f"Agent {aid} violated quota {budget_b}"

    # 2. Multi-generation evolution occurs when B = 25
    if budget_b >= 25:
        assert session.generation == 2
        assert any(p.generation == 2 for p in session.proposals)

    # 3. Cross-stage PhD Scholar contributions verified
    event_types = [e.event_type for e in session.events]
    assert any(p.is_wildcard_scholar for p in session.proposals), "Geometry Fellow wildcard missing"
    assert "scholar_patch_applied" in event_types, "Emergence Fellow SymPy rescue patch missing"

    # 4. Flawed P3 caught by SymPy and pruned by Referee Gate
    p3 = next(p for p in session.proposals if p.proposal_id == "P3")
    assert p3.verification.status == "FAILED"
    assert p3.pruned is True
    assert p3.referee_gate_penalty > 0

    # 5. Deterministic anti-self-voting invariant
    prop_authors = {p.proposal_id: p.author_id for p in session.proposals}
    for vote in session.votes:
        assert vote.voter_id != prop_authors[vote.target_proposal_id]

    # 6. Dual-Format Final Report (ASD-STE100 + Technical Math Paper)
    combined = session.report.to_combined_markdown()
    assert "Part I — Plain Simplified Technical English Report (ASD-STE100)" in combined
    assert "Part II — Technical Physics Paper (Mathematical Framework & Derivations)" in combined
    assert "$$" in session.report.technical_paper_markdown
    assert session.report.final_verification.status == "VERIFIED"
    final_provers = {c.prover for c in session.report.final_verification.checks}
    assert final_provers == {"sympy", "cadabra2", "lean4"}

    # Check ASD-STE100 sentence conciseness (plain sentences kept concise <= 26 words)
    ste_lines = [
        ln.strip()
        for ln in session.report.ste100_plain_english_markdown.splitlines()
        if ln.strip() and not ln.strip().startswith("#") and not ln.strip().startswith("*")
    ]
    for line in ste_lines:
        for sent in re.split(r"[.!?]+", line):
            words = [w for w in sent.strip().split() if w]
            assert len(words) <= 26, f"STE-100 sentence too long ({len(words)} words): {sent}"


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_fastapi_endpoints_and_report_export(tmp_path: Path) -> None:
    prev_store = app_module.STORE
    test_store = PersistenceStore(f"sqlite:///{tmp_path / 'api_test.db'}")
    set_persistence_store(test_store, clear_cache=True)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            idx = await client.get("/")
            assert idx.status_code == 200
            assert "Virtual Physics Institute" in idx.text

            presets = await client.get("/api/presets")
            assert presets.status_code == 200
            assert len(presets.json()["roster"]) == 6
            assert set(presets.json()["provers"].keys()) == {"sympy", "cadabra2", "lean4"}

            provers_ep = await client.get("/api/provers")
            assert provers_ep.status_code == 200
            assert provers_ep.json()["provers"]["cadabra2"]["available"] is True
            assert provers_ep.json()["provers"]["lean4"]["available"] is True

            # Step-by-phase session creation (auto_run=False)
            created = await client.post(
                "/api/sessions",
                json={
                    "problem": "Derive SU(N) k-string scaling",
                    "scenario_key": "qcd_k_string",
                    "budget_per_agent": 25,
                    "max_generations": 2,
                    "auto_run": False,
                },
            )
            assert created.status_code == 200
            sid = created.json()["session_id"]

            # Inject Seminar Chair directive
            dir_resp = await client.post(
                f"/api/sessions/{sid}/directive",
                json={"directive": "Verify D=4 natural-unit mass dimensions explicitly."},
            )
            assert dir_resp.status_code == 200

            # Step until completed
            current_phase = "idle"
            steps = 0
            while current_phase != "completed" and steps < 15:
                adv = await client.post(f"/api/sessions/{sid}/advance")
                assert adv.status_code == 200
                current_phase = adv.json()["phase"]
                steps += 1

            assert current_phase == "completed"

            # Download Dual-Format Markdown report
            md_resp = await client.get(f"/api/sessions/{sid}/report.md")
            assert md_resp.status_code == 200
            assert "ASD-STE100" in md_resp.text
            assert "Multi-Model Decorrelation:" in md_resp.text
            assert "Appendix: Automated Script Checks — Script Passed" in md_resp.text
            assert "Warning — Simulated Results:" in md_resp.text
            assert "Warning — AI Can Make Mistakes:" in md_resp.text
            assert "Cadabra2 Tensor & Bianchi/Fierz Contraction Check" in md_resp.text
            assert (
                "Lean 4 / PhysLean Formal Theorem Proof" in md_resp.text
                or "Lean 4 / PhysLean Equational Check (SymPy kernel, not a Lean proof)" in md_resp.text
            )
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        test_store.close()


@pytest.mark.asyncio
@pytest.mark.e2e
async def test_persistent_event_store_restart_hydration_and_mcts_branching(
    tmp_path: Path,
) -> None:
    prev_store = app_module.STORE
    db_file = tmp_path / "physics_institute_test.db"
    test_store = PersistenceStore(f"sqlite:///{db_file}")
    set_persistence_store(test_store, clear_cache=True)
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            # 1. Create an MCTS session with tight equal quota B = 6 per agent
            created = await client.post(
                "/api/sessions",
                json={
                    "problem": "SU(N_c) confining k-string MCTS tree exploration",
                    "scenario_key": "qcd_k_string",
                    "budget_per_agent": 6,
                    "max_generations": 2,
                    "search_mode": "mcts",
                    "mcts_rollouts": 2,
                    "auto_run": False,
                },
            )
            assert created.status_code == 200
            sid = created.json()["session_id"]

            # Advance Phase 1 (Brainstorm) and Phase 2 (Tri-Prover Verification)
            p1 = await client.post(f"/api/sessions/{sid}/advance")
            assert p1.json()["phase"] == "grounding_and_brainstorm"
            p2 = await client.post(f"/api/sessions/{sid}/advance")
            assert p2.json()["phase"] == "formalize_and_verify"

            pre_restart_calls = p2.json()["total_calls_used"]
            pre_restart_budgets = p2.json()["budgets"]
            assert pre_restart_calls > 0

            # 2. Simulate full server restart by clearing all in-memory sessions
            SESSIONS.clear()
            assert sid not in SESSIONS

            # Confirm session appears in persisted SQLite session listing
            listed = await client.get("/api/sessions")
            assert listed.status_code == 200
            assert any(s["session_id"] == sid for s in listed.json()["sessions"])

            # 3. Transparently resume across restart and verify exact budget & event preservation
            resumed = await client.post(f"/api/sessions/{sid}/resume")
            assert resumed.status_code == 200
            resumed_snap = resumed.json()
            assert resumed_snap["phase"] == "formalize_and_verify"
            assert resumed_snap["total_calls_used"] == pre_restart_calls
            assert resumed_snap["budgets"] == pre_restart_budgets

            # Advance remaining phases (Debate -> Referee Gate & Vote -> Automated MCTS Rollouts -> Publish)
            phase_now = resumed_snap["phase"]
            guard_steps = 0
            while phase_now != "completed" and guard_steps < 12:
                step_resp = await client.post(f"/api/sessions/{sid}/advance")
                assert step_resp.status_code == 200
                phase_now = step_resp.json()["phase"]
                guard_steps += 1
            assert phase_now == "completed"

            # 4. Inspect MCTS tree: root + Gen-1 nodes + automated UCT MCTS rollout nodes
            tree_resp = await client.get(f"/api/sessions/{sid}/tree")
            assert tree_resp.status_code == 200
            tree = tree_resp.json()
            node_ids = {n["node_id"] for n in tree["nodes"]}
            assert "root" in node_ids
            assert "N-P1" in node_ids
            assert any(nid.startswith("N-P-MCTS-") for nid in node_ids)
            assert tree["best_node_id"] is not None

            # Verify P3 failed node was pruned and masked from UCT exploration
            n_p3 = next(n for n in tree["nodes"] if n["node_id"] == "N-P3")
            assert n_p3["pruned"] is True
            assert n_p3["uct_score"] == -1.0

            # 5. Manual Checkpoint Branch Forking from historical checkpoint "N-P1"
            fork_resp = await client.post(
                f"/api/sessions/{sid}/fork",
                json={
                    "parent_node_id": "N-P1",
                    "branch_directive": "Test finite-temperature Polyakov loop deconfinement crossover",
                    "author_id": "scholar_1",
                },
            )
            assert fork_resp.status_code == 200
            fork_data = fork_resp.json()
            assert fork_data["forked_node"]["parent_node_id"] == "N-P1"
            assert fork_data["forked_node"]["is_manual_fork"] is True
            assert fork_data["forked_node"]["verification_status"] == "VERIFIED"

            # 6. Exhaust scholar_1's remaining global quota B = 6, simulate ANOTHER restart,
            # and prove scholar_1 CANNOT exceed B = 6 via branch forking!
            rem = fork_data["budgets"]["scholar_1"]["remaining"]
            for i in range(rem):
                ok_fork = await client.post(
                    f"/api/sessions/{sid}/fork",
                    json={
                        "parent_node_id": "root",
                        "branch_directive": f"Extra branch {i}",
                        "author_id": "scholar_1",
                    },
                )
                assert ok_fork.status_code == 200

            # Simulate second server restart after scholar_1 hit 6/6 calls
            SESSIONS.clear()

            overflow_fork = await client.post(
                f"/api/sessions/{sid}/fork",
                json={
                    "parent_node_id": "root",
                    "branch_directive": "Illegal 7th call past global quota B=6",
                    "author_id": "scholar_1",
                },
            )
            assert overflow_fork.status_code == 409
            assert "exhausted its hard quota of 6" in overflow_fork.json()["detail"]

            # Final sanity check: every agent across the entire persisted tree satisfies 0 <= used <= 6
            final_snap = (await client.get(f"/api/sessions/{sid}")).json()
            for aid, bstats in final_snap["budgets"].items():
                assert 0 <= bstats["used"] <= 6, f"Agent {aid} exceeded global quota across restarts!"
    finally:
        set_persistence_store(prev_store, clear_cache=True)
        test_store.close()
