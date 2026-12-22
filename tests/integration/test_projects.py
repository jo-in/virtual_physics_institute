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
    MIGRATIONS_DIR,
    PersistenceStore,
    _split_sql_statements,
)
from backend.scenarios import PRESET_SCENARIOS


def _client(host: str = "127.0.0.1") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(host, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest.mark.integration
def test_fallback_ddl_matches_migration_file() -> None:
    sql_text = (MIGRATIONS_DIR / "007_projects.sql").read_text(encoding="utf-8")
    assert _split_sql_statements(_FALLBACK_PROJECTS_DDL) == _split_sql_statements(sql_text)
    search_mode_sql = (MIGRATIONS_DIR / "010_project_search_mode.sql").read_text(encoding="utf-8")
    assert _split_sql_statements(_FALLBACK_PROJECT_SEARCH_MODE_DDL) == _split_sql_statements(
        search_mode_sql
    )


@pytest.mark.integration
def test_default_projects_are_seeded_from_preset_scenarios(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'seed.db'}")
    try:
        assert "007_projects" in store.applied_migrations()
        projects = store.list_projects()
        # Fresh install: only the seeded defaults, and no "legacy" project.
        assert [p.project_id for p in projects] == [s["key"] for s in PRESET_SCENARIOS]
        for project, scenario in zip(projects, PRESET_SCENARIOS, strict=True):
            assert project.is_default is True
            assert project.title == scenario["title"]
            assert project.core_question == scenario["problem"]
            assert project.boundary_conditions
            assert project.symmetries
            assert project.known_constraints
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

        migration = (MIGRATIONS_DIR / "007_projects.sql").read_text(encoding="utf-8")
        for stmt in _split_sql_statements(migration):
            conn.execute(stmt)
        conn.commit()

        rows = dict(conn.execute("SELECT session_id, project_id FROM vpi_sessions").fetchall())
        assert rows == {"matches": preset["key"], "custom": "legacy", "other": "legacy"}
        legacy = conn.execute(
            "SELECT title, is_default FROM vpi_projects WHERE project_id = 'legacy'"
        ).fetchone()
        assert legacy == ("Unassigned Sessions", 0)
    finally:
        conn.close()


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
            # Seeded projects are listed.
            res = await c.get("/api/projects")
            assert res.status_code == 200
            assert [p["project_id"] for p in res.json()["projects"]] == [
                "qcd_k_string",
                "black_hole_page_curve",
                "qcd_vacuum_dark_energy",
            ]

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
