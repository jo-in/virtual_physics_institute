"""Integration tests for persistent researcher roster, soft-deletion, and default restoration."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from backend.app import app, set_persistence_store
from backend.orchestrator import DeliberationSession
from backend.persistence import PersistenceStore
from backend.schemas import AgentProfile, ZoneId


def _client(host: str = "127.0.0.1") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(host, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.integration
def test_roster_persistence_crud_and_soft_delete(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'roster.db'}"
    store = PersistenceStore(db_url)
    try:
        # 1. Seeding check: 6 default researchers are present
        active = store.list_researchers(include_inactive=False)
        assert len(active) == 6
        assert all(r.is_default and r.is_active for r in active)

        # 2. Add custom researcher
        dirac = AgentProfile(
            agent_id="dirac",
            name="Dr. Paul Dirac",
            role_title="Relativistic Quantum Theorist",
            specialty="Spinor equations, antiparticles, and Hamiltonian constraints",
            home_zone=ZoneId.CHALKBOARD,
            is_scholar=False,
            avatar_color="#38bdf8",
            initials="PD",
        )
        saved = store.upsert_researcher(dirac)
        assert saved.agent_id == "dirac"
        assert saved.is_active is True
        assert saved.is_default is False

        # 3. List should now have 7 active
        active_after = store.list_researchers(include_inactive=False)
        assert len(active_after) == 7
        assert any(r.agent_id == "dirac" for r in active_after)

        # 4. Soft delete custom researcher
        assert store.soft_delete_researcher("dirac") is True
        assert len(store.list_researchers(include_inactive=False)) == 6
        all_including_inactive = store.list_researchers(include_inactive=True)
        assert len(all_including_inactive) == 7

        # Verify row still exists in database (NO hard deletion)
        with store._connect() as conn:
            cur = conn.cursor()
            cur.execute("SELECT agent_id, is_active FROM vpi_researchers WHERE agent_id = 'dirac'")
            row = cur.fetchone()
            assert row is not None
            assert row[0] == "dirac"
            assert int(row[1]) == 0

        # 5. Soft delete a default researcher
        assert store.soft_delete_researcher("theorist") is True
        assert len(store.list_researchers(include_inactive=False)) == 5

        # 6. Restore defaults
        restored = store.restore_default_roster()
        restored_ids = {r.agent_id for r in restored}
        assert "theorist" in restored_ids
        assert len([r for r in restored if r.is_default]) == 6
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_researcher_api_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    store = PersistenceStore(f"sqlite:///{tmp_path / 'api_roster.db'}")
    set_persistence_store(store)
    try:
        async with _client("127.0.0.1") as c:
            # 1. GET /api/researchers
            res = await c.get("/api/researchers")
            assert res.status_code == 200
            data = res.json()
            assert len(data["researchers"]) == 6

            # 2. POST /api/researchers
            create_res = await c.post(
                "/api/researchers",
                json={
                    "agent_id": "feynman",
                    "name": "Dr. Richard Feynman",
                    "role_title": "Quantum Electrodynamics Pioneer",
                    "specialty": "Path integrals, diagrammatic perturbation theory, and superfluidity",
                    "home_zone": "compute_lab",
                    "is_scholar": False,
                    "avatar_color": "#f43f5e",
                    "initials": "RF",
                },
            )
            assert create_res.status_code == 200
            assert create_res.json()["ok"] is True
            assert create_res.json()["researcher"]["agent_id"] == "feynman"

            # Check GET /api/presets reflects 7 researchers
            presets_res = await c.get("/api/presets")
            assert presets_res.status_code == 200
            assert len(presets_res.json()["roster"]) == 7

            # 3. DELETE /api/researchers/feynman
            del_res = await c.delete("/api/researchers/feynman")
            assert del_res.status_code == 200
            assert del_res.json()["deleted"] is True

            # 4. DELETE non-existent returns 404
            del_404 = await c.delete("/api/researchers/nonexistent")
            assert del_404.status_code == 404

            # 5. POST /api/researchers/restore-defaults
            restore_res = await c.post("/api/researchers/restore-defaults")
            assert restore_res.status_code == 200
            assert restore_res.json()["ok"] is True
            assert len(restore_res.json()["researchers"]) >= 6
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_session_initializes_with_dynamic_database_roster(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'session_roster.db'}")
    try:
        # Add custom researcher to DB
        store.upsert_researcher(
            AgentProfile(
                agent_id="bohr",
                name="Dr. Niels Bohr",
                role_title="Complementarity & Atomic Structure Pioneer",
                specialty="Atomic transitions, correspondence principle, and quantum philosophy",
                home_zone=ZoneId.PODIUM,
                is_scholar=False,
                avatar_color="#a855f7",
                initials="NB",
            )
        )

        session = DeliberationSession(
            problem="Calculate electron energy levels under strong magnetic field",
            scenario_key="qcd_k_string",
            budget_per_agent=6,
            max_generations=1,
            search_mode="standard",
            store=store,
            pace_seconds=0.0,
        )

        assert "bohr" in session.agents
        assert session.agents["bohr"].profile.name == "Dr. Niels Bohr"
        assert session.budget.max_calls_per_agent == 6
        assert len(session.agents) == 7

        # Run session to verify custom agent participates without error
        await session.run_all()
        assert session.phase.value == "completed"
        assert session.report is not None
    finally:
        store.close()


_DEFAULT_IDS = ["theorist", "computational", "phenomenologist", "referee", "scholar_1", "scholar_2"]


@pytest.mark.integration
def test_default_roles_are_seeded_by_migration(tmp_path: Path) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'roles.db'}")
    try:
        roles = {r.agent_id: r.role for r in store.list_researchers()}
        assert roles == {
            "theorist": "formal_theorist",
            "computational": "computational",
            "phenomenologist": "phenomenologist",
            "referee": "referee",
            "scholar_1": "scholar",
            "scholar_2": "repair_scholar",
        }
        assert "006_researcher_roles" in store.applied_migrations()
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("search_mode", ["standard", "mcts"])
@pytest.mark.parametrize("removed", _DEFAULT_IDS)
async def test_session_completes_when_any_default_researcher_is_deactivated(
    tmp_path: Path, removed: str, search_mode: str
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'minus_one.db'}")
    try:
        assert store.soft_delete_researcher(removed) is True
        session = DeliberationSession(
            problem="Calculate string tension",
            scenario_key="qcd_k_string",
            budget_per_agent=12,
            max_generations=2,
            search_mode=search_mode,  # type: ignore[arg-type]
            store=store,
            pace_seconds=0.0,
        )
        assert removed not in session.agents
        await session.run_all()
        assert session.phase.value == "completed"
        assert session.report is not None
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
@pytest.mark.parametrize("search_mode", ["standard", "mcts"])
async def test_session_runs_with_fully_custom_team(tmp_path: Path, search_mode: str) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'custom_team.db'}")
    try:
        for aid in _DEFAULT_IDS:
            store.soft_delete_researcher(aid)
        team = [
            ("ada", "proposer", ZoneId.CHALKBOARD),
            ("grace", "formal_theorist", ZoneId.CHALKBOARD),
            ("alan", "referee", ZoneId.PODIUM),
        ]
        for aid, role, zone in team:
            store.upsert_researcher(
                AgentProfile(
                    agent_id=aid,
                    name=f"Dr. {aid.title()}",
                    role_title=f"Custom {role}",
                    specialty="Custom specialty",
                    home_zone=zone,
                    avatar_color="#123456",
                    initials=aid[:2].upper(),
                    role=role,  # type: ignore[arg-type]
                )
            )

        session = DeliberationSession(
            problem="Calculate string tension",
            scenario_key="qcd_k_string",
            budget_per_agent=12,
            max_generations=2,
            search_mode=search_mode,  # type: ignore[arg-type]
            store=store,
            pace_seconds=0.0,
        )
        assert set(session.agents) == {"ada", "grace", "alan"}
        assert session.role_agent("referee") == "alan"
        assert session.role_agent("formal_theorist") == "grace"
        assert session.role_agent("scholar") == "grace"  # falls back to formal theorist
        await session.run_all()
        assert session.phase.value == "completed"
        assert session.report is not None
        assert {p.author_id for p in session.proposals} <= {"ada", "grace"}
        assert session.report.decorrelation is not None
    finally:
        store.close()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_api_rejects_deactivation_that_breaks_required_team_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VPI_API_TOKEN", raising=False)
    store = PersistenceStore(f"sqlite:///{tmp_path / 'guard.db'}")
    set_persistence_store(store)
    try:
        for aid in ("theorist", "computational", "phenomenologist", "scholar_1"):
            store.soft_delete_researcher(aid)
        # Remaining: referee + scholar_2 -> removing either leaves <2 researchers.
        async with _client("127.0.0.1") as c:
            res = await c.delete("/api/researchers/scholar_2")
            assert res.status_code == 400
            # Adding a second referee keeps >=2 but leaves no proposer once scholar_2 is removed.
            add = await c.post(
                "/api/researchers",
                json={
                    "agent_id": "ref2",
                    "name": "Dr. Second Referee",
                    "role_title": "Second Referee",
                    "specialty": "Counterexamples",
                    "role": "referee",
                    "initials": "SR",
                },
            )
            assert add.status_code == 200
            assert add.json()["researcher"]["role"] == "referee"
            res = await c.delete("/api/researchers/scholar_2")
            assert res.status_code == 400
            assert "non-referee" in res.json()["detail"]
            # Deactivating a second referee is fine while a proposer remains.
            res = await c.delete("/api/researchers/ref2")
            assert res.status_code == 200
    finally:
        store.close()
