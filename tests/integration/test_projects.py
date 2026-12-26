"""Tests for projects: migration/seed/back-fill, persistence CRUD, REST API, and project-scoped sessions."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx
import pytest

from backend.app import app, set_persistence_store
from backend.orchestrator import DeliberationSession
from backend.persistence import (
    _FALLBACK_PROJECT_SEARCH_MODE_DDL,
    _FALLBACK_PROJECTS_DDL,
    _FALLBACK_TIER2_LIVE_PROJECTS_DDL,
    MIGRATIONS_DIR,
    PersistenceStore,
    _split_sql_statements,
)
from backend.scenarios import PRESET_SCENARIOS


def _client(host: str = "127.0.0.1") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(host, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.integration
def test_fallback_ddl_matches_migration_file() -> None:
    sql_text = (MIGRATIONS_DIR / "007_projects.sql").read_text(encoding="utf-8")
    assert _split_sql_statements(_FALLBACK_PROJECTS_DDL) == _split_sql_statements(sql_text)
    search_mode_sql = (MIGRATIONS_DIR / "010_project_search_mode.sql").read_text(encoding="utf-8")
    assert _split_sql_statements(_FALLBACK_PROJECT_SEARCH_MODE_DDL) == _split_sql_statements(
        search_mode_sql
    )
    tier2_sql = (MIGRATIONS_DIR / "015_tier2_live_projects.sql").read_text(encoding="utf-8")
    assert _split_sql_statements(_FALLBACK_TIER2_LIVE_PROJECTS_DDL) == _split_sql_statements(
        tier2_sql
    )


@pytest.mark.integration
def test_default_projects_are_seeded_from_preset_scenarios(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'seed.db'}")
    try:
        assert "007_projects" in store.applied_migrations()
        assert "015_tier2_live_projects" in store.applied_migrations()
        projects = store.list_projects()
        # Fresh install: 3 protected preset defaults + 2 deletable Tier 2 live-only starter benchmarks.
        preset_ids = [s["key"] for s in PRESET_SCENARIOS]
        tier2_ids = ["qcd_beta_2loop_caswell", "holographic_rt_interval_cft2"]
        assert [p.project_id for p in projects] == [*preset_ids, *tier2_ids]
        for project, scenario in zip(projects[: len(preset_ids)], PRESET_SCENARIOS, strict=True):
            assert project.is_default is True
            assert project.requires_live_llm is False
            assert project.title == scenario["title"]
            assert project.core_question == scenario["problem"]
            assert project.boundary_conditions
            assert project.symmetries
            assert project.known_constraints
        for tier2_proj in projects[len(preset_ids) :]:
            assert tier2_proj.is_default is False
            assert tier2_proj.requires_live_llm is True
            combined = " ".join(
                [
                    tier2_proj.title,
                    tier2_proj.core_question,
                    tier2_proj.boundary_conditions,
                    tier2_proj.symmetries,
                    tier2_proj.known_constraints,
                ]
            )
            # Must not leak exact closed-form answers or numerical targets.
            for forbidden in ("102", "-302/3", "34/3", "sinh("):
                assert forbidden not in combined
    finally:
        store.close()


@pytest.mark.integration
def test_create_and_get_project(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'create.db'}")
    try:
        a = store.create_project(
            title="Casimir Effect: Zeta Regularization!",
            core_question="Why is the regularized vacuum energy finite?",
            boundary_conditions="Perfectly conducting parallel plates",
            symmetries="Translation invariance parallel to the plates",
            known_constraints="Force must be attractive",
        )
        b = store.create_project(title="Casimir Effect: Zeta Regularization!", core_question="Again")
        assert a.project_id != b.project_id  # equal titles never collide
        assert a.project_id.startswith("casimir-effect-zeta-regularization-")
        assert len(a.project_id) <= 64
        assert a.is_default is False
        assert store.get_project(a.project_id) == a
        assert store.get_project("does-not-exist") is None
        assert b.boundary_conditions == b.symmetries == b.known_constraints == ""

        ids = [p.project_id for p in store.list_projects()]
        assert ids[:3] == ["qcd_k_string", "black_hole_page_curve", "qcd_vacuum_dark_energy"]
        assert ids[-2:] == [a.project_id, b.project_id]
    finally:
        store.close()


@pytest.mark.integration
def test_migration_backfills_existing_sessions(tmp_path: Path) -> None:
    """Sessions that predate projects join their seeded project, else an 'Unassigned Sessions' project."""
    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    try:
        files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        before = [p for p in files if p.stem < "007_projects"]
        for path in before:
            for stmt in _split_sql_statements(path.read_text(encoding="utf-8")):
                conn.execute(stmt)

        preset = PRESET_SCENARIOS[0]

        def add_session(sid: str, problem: str, scenario_key: str) -> None:
            conn.execute(
                """
                INSERT INTO vpi_sessions (
                    session_id, problem, scenario_key, phase, generation, max_generations,
                    budget_per_agent, search_mode, mcts_rollouts, exploration_c,
                    decorrelation_preset, config_json, state_json, created_at, updated_at
                ) VALUES (?, ?, ?, 'idle', 1, 2, 5, 'standard', 1, 1.0, 'uniform', '{}', '{}', 't', 't')
                """,
                (sid, problem, scenario_key),
            )

        add_session("matches", preset["problem"], preset["key"])
        add_session("custom", "A custom problem sent with the qcd key", preset["key"])
        add_session("other", "Something else", "some_other_key")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS vpi_schema_migrations (
                version TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
            """
        )
        for path in before:
            conn.execute(
                "INSERT INTO vpi_schema_migrations (version, applied_at) VALUES (?, 't')",
                (path.stem,),
            )
        conn.commit()
    finally:
        conn.close()

    store = PersistenceStore(f"sqlite:///{db_path}")
    try:
        with store.connection() as conn2:
            rows = dict(conn2.execute("SELECT session_id, project_id FROM vpi_sessions").fetchall())
            assert rows == {"matches": preset["key"], "custom": "legacy", "other": "legacy"}
            legacy = conn2.execute(
                "SELECT title, is_default FROM vpi_projects WHERE project_id = 'legacy'"
            ).fetchone()
            assert tuple(legacy) == ("Unassigned Sessions", 0)
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_session_project_id_persists_and_filters(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'sessions.db'}")
    try:
        in_a = DeliberationSession(
            problem="Problem A",
            budget_per_agent=5,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
            project_id="qcd_k_string",
        )
        in_b = DeliberationSession(
            problem="Problem B",
            budget_per_agent=5,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
            project_id="black_hole_page_curve",
        )
        assert in_a.snapshot()["project_id"] == "qcd_k_string"

        restored = DeliberationSession.restore_from_store(in_a.session_id, store)
        assert restored is not None
        assert restored.project_id == "qcd_k_string"

        assert [s["session_id"] for s in store.list_sessions(project_id="qcd_k_string")] == [
            in_a.session_id
        ]
        assert [s["session_id"] for s in store.list_sessions(project_id="black_hole_page_curve")] == [
            in_b.session_id
        ]
        assert store.list_sessions(project_id="nope") == []
        assert {s["session_id"] for s in store.list_sessions()} == {in_a.session_id, in_b.session_id}
        assert store.list_sessions(owner_id="someone-else", project_id="qcd_k_string") == []
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_projects_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    store = PersistenceStore(f"sqlite:///{tmp_path / 'api_projects.db'}")
    set_persistence_store(store)
    try:
        async with _client() as c:
            # Seeded projects are listed (3 defaults + 2 Tier 2 live-only benchmarks).
            res = await c.get("/api/projects")
            assert res.status_code == 200
            assert [p["project_id"] for p in res.json()["projects"]] == [
                "qcd_k_string",
                "black_hole_page_curve",
                "qcd_vacuum_dark_energy",
                "qcd_beta_2loop_caswell",
                "holographic_rt_interval_cft2",
            ]

            # Tier 2 live-only projects reject provider='benchmark' (no silent blueprint bleed).
            blocked = await c.post(
                "/api/sessions",
                json={
                    "project_id": "qcd_beta_2loop_caswell",
                    "problem": "Derive beta_1(N_c, N_f).",
                    "auto_run": False,
                    "llm_config": {"provider": "benchmark"},
                },
            )
            assert blocked.status_code == 400
            assert "live-LLM benchmark" in blocked.json()["detail"]

            # Live provider config is accepted on Tier 2 live-only projects.
            allowed = await c.post(
                "/api/sessions",
                json={
                    "project_id": "qcd_beta_2loop_caswell",
                    "problem": "Derive beta_1(N_c, N_f).",
                    "auto_run": False,
                    "llm_config": {"provider": "openai", "model": "gpt-4o", "api_key": "sk-test"},
                },
            )
            assert allowed.status_code == 200, allowed.text

            # Create: values are trimmed and the id is generated by the server.
            created = await c.post(
                "/api/projects",
                json={
                    "title": "  Casimir Effect  ",
                    "core_question": "Why is the vacuum energy finite?",
                    "boundary_conditions": "Parallel plates",
                    "symmetries": "Translation invariance",
                    "known_constraints": "Attractive force",
                    "search_mode": "beam_search",
                },
            )
            assert created.status_code == 200, created.text
            project = created.json()["project"]
            assert project["title"] == "Casimir Effect"
            assert project["search_mode"] == "beam_search"
            assert project["is_default"] is False
            pid = project["project_id"]
            listed = (await c.get("/api/projects")).json()["projects"]
            assert listed[-1]["project_id"] == pid

            # Update project default search_mode via PATCH.
            patched = await c.patch(
                f"/api/projects/{pid}",
                json={"search_mode": "sequential_halving"},
            )
            assert patched.status_code == 200, patched.text
            assert patched.json()["project"]["search_mode"] == "sequential_halving"
            assert (await c.patch("/api/projects/does-not-exist", json={"search_mode": "mcts"})).status_code == 404

            # Validation: required fields, whitespace-only, and length limits.
            invalid_payloads = [
                {"core_question": "no title"},
                {"title": "   ", "core_question": "blank title"},
                {"title": "No question", "core_question": "   "},
                {"title": "x" * 201, "core_question": "q"},
                {"title": "t", "core_question": "q" * 1501},
                {"title": "t", "core_question": "q", "symmetries": "s" * 751},
            ]
            for payload in invalid_payloads:
                bad = await c.post("/api/projects", json=payload)
                assert bad.status_code == 422, payload

            # A project-scoped session shows up only under its own project.
            session_payload = {
                "problem": "Why is the vacuum energy finite?",
                "scenario_key": pid,
                "budget_per_agent": 5,
                "max_generations": 1,
                "search_mode": "standard",
                "auto_run": False,
            }
            ok = await c.post("/api/sessions", json={**session_payload, "project_id": pid})
            assert ok.status_code == 200, ok.text
            assert ok.json()["project_id"] == pid
            sid = ok.json()["session_id"]

            in_project = (await c.get(f"/api/sessions?project_id={pid}")).json()["sessions"]
            assert [s["session_id"] for s in in_project] == [sid]
            assert in_project[0]["project_id"] == pid
            other = (await c.get("/api/sessions?project_id=qcd_k_string")).json()["sessions"]
            assert other == []
            assert (await c.get(f"/api/sessions/{sid}")).json()["project_id"] == pid

            # Unknown project -> 404, malformed -> 422, omitted -> still allowed (API compatibility).
            unknown = await c.post("/api/sessions", json={**session_payload, "project_id": "nope"})
            assert unknown.status_code == 404
            malformed = await c.post("/api/sessions", json={**session_payload, "project_id": "a b!"})
            assert malformed.status_code == 422
            assert (await c.get("/api/sessions?project_id=a%20b!")).status_code == 422
            legacy_style = await c.post("/api/sessions", json=session_payload)
            assert legacy_style.status_code == 200
            assert legacy_style.json()["project_id"] == ""
    finally:
        store.close()


@pytest.mark.integration
async def test_delete_project_protects_defaults_and_supports_cascade_and_preserve(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from backend.app import SESSION_TASKS, SESSIONS
    from backend.latex_extractor import PaperExtraction
    from backend.lemma_graph import LemmaGraph, LemmaNode
    from backend.schemas import ArxivPaper

    store = PersistenceStore(f"sqlite:///{tmp_path / 'delete_projects.db'}")
    set_persistence_store(store)
    try:
        async with _client() as c:
            # 1. Default seeded projects cannot be deleted.
            for default_id in ("qcd_k_string", "black_hole_page_curve", "qcd_vacuum_dark_energy"):
                r = await c.delete(f"/api/projects/{default_id}")
                assert r.status_code == 400
                assert store.get_project(default_id) is not None

            # 2. Unknown project returns 404.
            assert (await c.delete("/api/projects/does-not-exist")).status_code == 404

            # 3. Cascade delete removes custom project + sessions, lemma graphs, refs, and extractions.
            p_cas = store.create_project(title="Cascade Target", core_question="Q1")
            s_cas_resp = await c.post(
                "/api/sessions",
                json={
                    "problem": "Q1",
                    "scenario_key": p_cas.project_id,
                    "project_id": p_cas.project_id,
                    "budget_per_agent": 5,
                    "max_generations": 1,
                    "search_mode": "standard",
                    "auto_run": False,
                },
            )
            assert s_cas_resp.status_code == 200
            sid_cas = s_cas_resp.json()["session_id"]
            assert sid_cas in SESSIONS

            # Attach a lemma graph, pinned reference, and LaTeX extraction.
            lg = LemmaGraph(session_id=sid_cas)
            lg.add_lemma(LemmaNode(lemma_id="L1", title="Base", statement="x = x"))
            store.save_lemma_graph(lg)
            ref_cas = store.upsert_project_reference(
                p_cas.project_id,
                ArxivPaper(
                    arxiv_id="2401.11111",
                    title="Cascade Ref",
                    authors=["A. Author"],
                    published="2024-01-01",
                    primary_category="hep-th",
                    summary="Cascade ref summary.",
                    url="https://arxiv.org/abs/2401.11111",
                ),
            )
            store.save_reference_extraction(
                PaperExtraction(
                    arxiv_id="2401.11111",
                    reference_id=ref_cas.reference_id,
                    source_format="plain_tex",
                )
            )

            # Active running task blocks deletion with 409.
            dummy_task: asyncio.Task[None] = asyncio.create_task(asyncio.sleep(30))
            SESSION_TASKS[sid_cas] = dummy_task
            try:
                blocked = await c.delete(f"/api/projects/{p_cas.project_id}?cascade=true")
                assert blocked.status_code == 409
            finally:
                dummy_task.cancel()
                SESSION_TASKS.pop(sid_cas, None)

            del_cas = await c.delete(f"/api/projects/{p_cas.project_id}?cascade=true")
            assert del_cas.status_code == 200, del_cas.text
            body_cas = del_cas.json()
            assert body_cas["deleted"] is True
            assert body_cas["cascade"] is True
            assert body_cas["deleted_sessions"] == 1
            assert body_cas["deleted_references"] == 1
            assert store.get_project(p_cas.project_id) is None
            assert store.load_session_record(sid_cas) is None
            assert store.load_lemma_graph(sid_cas) is None
            assert store.list_project_references(p_cas.project_id) == []
            assert store.load_reference_extraction(ref_cas.reference_id) is None
            assert sid_cas not in SESSIONS

            # 4. Non-cascade delete preserves sessions & references under 'legacy' (Unassigned Sessions).
            p_keep = store.create_project(title="Preserve Target", core_question="Q2")
            s_keep_resp = await c.post(
                "/api/sessions",
                json={
                    "problem": "Q2",
                    "scenario_key": p_keep.project_id,
                    "project_id": p_keep.project_id,
                    "budget_per_agent": 5,
                    "max_generations": 1,
                    "search_mode": "standard",
                    "auto_run": False,
                },
            )
            assert s_keep_resp.status_code == 200
            sid_keep = s_keep_resp.json()["session_id"]
            ref_keep = store.upsert_project_reference(
                p_keep.project_id,
                ArxivPaper(
                    arxiv_id="2401.22222",
                    title="Preserved Ref",
                    authors=["B. Author"],
                    published="2024-01-02",
                    primary_category="hep-th",
                    summary="Preserved ref summary.",
                    url="https://arxiv.org/abs/2401.22222",
                ),
            )
            store.save_reference_extraction(
                PaperExtraction(
                    arxiv_id="2401.22222",
                    reference_id=ref_keep.reference_id,
                    source_format="plain_tex",
                )
            )

            del_keep = await c.delete(f"/api/projects/{p_keep.project_id}?cascade=false")
            assert del_keep.status_code == 200, del_keep.text
            body_keep = del_keep.json()
            assert body_keep["deleted"] is True
            assert body_keep["cascade"] is False
            assert body_keep["reassigned_sessions"] == 1
            assert body_keep["reassigned_references"] == 1
            assert store.get_project(p_keep.project_id) is None
            assert store.get_project("legacy") is not None
            kept_rec = store.load_session_record(sid_keep)
            assert kept_rec is not None and kept_rec["project_id"] == "legacy"
            assert SESSIONS[sid_keep].project_id == "legacy"
            legacy_refs = store.list_project_references("legacy")
            assert [r.reference_id for r in legacy_refs] == [ref_keep.reference_id]
            assert store.load_reference_extraction(ref_keep.reference_id) is not None

            # 5. Non-admin caller receives 403 when API tokens are configured.
            monkeypatch.setenv("VPI_API_TOKENS", "alice:alice-secret:user,boss:boss-secret:admin")
            p_auth = store.create_project(title="Auth Target", core_question="Q3")
            forbidden = await c.delete(
                f"/api/projects/{p_auth.project_id}",
                headers={"Authorization": "Bearer alice-secret"},
            )
            assert forbidden.status_code == 403
            allowed = await c.delete(
                f"/api/projects/{p_auth.project_id}",
                headers={"Authorization": "Bearer boss-secret"},
            )
            assert allowed.status_code == 200
    finally:
        store.close()
