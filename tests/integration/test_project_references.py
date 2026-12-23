"""Integration tests for URL-pinned project reference papers."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from backend.app import app, set_persistence_store
from backend.orchestrator import DeliberationSession
from backend.persistence import (
    _FALLBACK_PROJECT_REFERENCES_DDL,
    MIGRATIONS_DIR,
    PersistenceStore,
    _split_sql_statements,
)
from backend.schemas import ArxivPaper, compress_blackboard


def _client(host: str = "127.0.0.1") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(host, 5000))
    return httpx.AsyncClient(transport=transport, base_url="http://localhost")


@pytest.mark.integration
def test_project_references_fallback_ddl_matches_migration() -> None:
    sql_text = (MIGRATIONS_DIR / "011_project_references.sql").read_text(encoding="utf-8")
    assert _split_sql_statements(_FALLBACK_PROJECT_REFERENCES_DDL) == _split_sql_statements(
        sql_text
    )


@pytest.mark.integration
async def test_project_references_api_and_phase1_grounding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = PersistenceStore(f"sqlite:///{tmp_path / 'refs.db'}")
    set_persistence_store(store)

    resolved_paper = ArxivPaper(
        arxiv_id="2506.14182",
        title="DESI results and Dark Energy from QCD topological sectors",
        authors=["Ludovic Van Waerbeke", "Ariel Zhitnitsky"],
        published="2025-06-17",
        primary_category="hep-ph",
        summary="QCD vacuum energy density scales as H Lambda_QCD^3.",
        key_constraint="",
        url="https://arxiv.org/abs/2506.14182",
        user_added=True,
    )

    async def _fake_resolve(url: str, **_kwargs: object) -> ArxivPaper:
        return resolved_paper.model_copy(update={"url": url})

    monkeypatch.setattr("backend.app.resolve_paper_from_url", _fake_resolve)

    try:
        async with _client() as c:
            # Create a session on the qcd_k_string project.
            sess_res = await c.post(
                "/api/sessions",
                json={
                    "problem": "Test problem",
                    "scenario_key": "qcd_k_string",
                    "project_id": "qcd_k_string",
                    "budget_per_agent": 5,
                    "max_generations": 1,
                    "search_mode": "standard",
                    "auto_run": False,
                },
            )
            assert sess_res.status_code == 200
            sid = sess_res.json()["session_id"]

            # Add paper by URL and attach to the active session.
            add_res = await c.post(
                "/api/projects/qcd_k_string/references",
                json={"url": "https://arxiv.org/abs/2506.14182", "session_id": sid},
            )
            assert add_res.status_code == 200, add_res.text
            added = add_res.json()["paper"]
            assert added["reference_id"]
            assert added["user_added"] is True
            ref_id = added["reference_id"]

            # Listed on project references and attached to active session snapshot.
            list_res = await c.get("/api/projects/qcd_k_string/references")
            assert list_res.status_code == 200
            assert len(list_res.json()["references"]) == 1

            snap = (await c.get(f"/api/sessions/{sid}")).json()
            assert any(p["url"] == "https://arxiv.org/abs/2506.14182" for p in snap["papers"])

            # Delete reference.
            del_res = await c.delete(
                f"/api/projects/qcd_k_string/references/{ref_id}?session_id={sid}"
            )
            assert del_res.status_code == 200
            assert del_res.json()["deleted"] is True
            assert (await c.get("/api/projects/qcd_k_string/references")).json()["references"] == []

            # Re-add and verify Phase 1 grounding + blackboard prioritize user-pinned reference.
            await c.post(
                "/api/projects/qcd_k_string/references",
                json={"url": "https://arxiv.org/abs/2506.14182"},
            )
            session = DeliberationSession(
                problem="Test problem",
                scenario_key="qcd_k_string",
                project_id="qcd_k_string",
                budget_per_agent=5,
                max_generations=1,
                search_mode="standard",
                pace_seconds=0.0,
                store=store,
            )
            await session._run_phase1_grounding_and_brainstorm()
            assert session.papers[0].user_added is True
            assert session.papers[0].url == "https://arxiv.org/abs/2506.14182"
            bb = compress_blackboard(
                session.problem,
                session.generation,
                session.directives,
                session.papers,
                session.proposals,
                session.critiques,
            )
            assert bb["pinned_arxiv_constraints"][0]["arxiv_id"] == "2506.14182"

            # Remove an existing non-user-added Phase 1 paper from a persisted session via API.
            async def _auto_arxiv(_problem: str, max_results: int = 4) -> list[ArxivPaper]:
                return [
                    ArxivPaper(
                        arxiv_id="hep-th/9503163",
                        title="Dynamics of SU(N) Supersymmetric Gauge Theory",
                        authors=["M. R. Douglas", "S. H. Shenker"],
                        published="1995-03-24",
                        primary_category="hep-th",
                        summary="Confining string tensions.",
                        url="https://arxiv.org/abs/hep-th/9503163",
                    )
                ]

            monkeypatch.setattr("backend.orchestrator.fetch_arxiv_papers", _auto_arxiv)
            session2_res = await c.post(
                "/api/sessions",
                json={
                    "problem": "Test problem",
                    "scenario_key": "qcd_k_string",
                    "project_id": "qcd_k_string",
                    "budget_per_agent": 5,
                    "max_generations": 1,
                    "search_mode": "standard",
                    "auto_run": False,
                },
            )
            assert session2_res.status_code == 200
            sid2 = session2_res.json()["session_id"]
            adv = await c.post(f"/api/sessions/{sid2}/advance")
            assert adv.status_code == 200
            snap2 = adv.json()
            auto_paper = next(p for p in snap2["papers"] if not p.get("user_added"))

            # Validation: blank query -> 422; unknown paper -> 404.
            assert (await c.delete(f"/api/sessions/{sid2}/papers")).status_code == 422
            assert (
                await c.delete(f"/api/sessions/{sid2}/papers?arxiv_id=nonexistent")
            ).status_code == 404

            # Delete existing Phase 1 paper and verify persistence across store hydration.
            del_paper = await c.delete(
                f"/api/sessions/{sid2}/papers?arxiv_id={auto_paper['arxiv_id']}"
            )
            assert del_paper.status_code == 200
            assert not any(
                p["arxiv_id"] == auto_paper["arxiv_id"] for p in del_paper.json()["papers"]
            )
            restored = DeliberationSession.restore_from_store(sid2, store, pace_seconds=0.0)
            assert restored is not None
            assert not any(p.arxiv_id == auto_paper["arxiv_id"] for p in restored.papers)
            bb2 = compress_blackboard(
                restored.problem,
                restored.generation,
                restored.directives,
                restored.papers,
                restored.proposals,
                restored.critiques,
            )
            assert not any(
                c["arxiv_id"] == auto_paper["arxiv_id"]
                for c in bb2["pinned_arxiv_constraints"]
            )
    finally:
        store.close()
