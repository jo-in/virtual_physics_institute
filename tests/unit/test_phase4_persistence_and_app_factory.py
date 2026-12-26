"""Unit tests for Phase 4 persistence prefixing, safety audit, seeds, and paper resolver."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from backend import paper_resolver
from backend.auth_sessions import AuthSessionStore
from backend.core.contracts import SafetyVerdict
from backend.core.safety import SafetyAuditRecord
from backend.persistence import (
    _FALLBACK_DOMAIN_ID_AND_SAFETY_AUDIT_DDL,
    _FALLBACK_PROJECTS_DDL,
    _FALLBACK_QCD_VACUUM_DE_DDL,
    _FALLBACK_ROLES_DDL,
    _FALLBACK_ROSTER_DDL,
    _FALLBACK_TIER2_LIVE_PROJECTS_DDL,
    MIGRATIONS_DIR,
    PersistenceStore,
    _split_sql_statements,
)
from backend.schemas import ArxivPaper
from backend.security import Principal


@pytest.mark.unit
def test_custom_table_prefix_creates_prefixed_tables_and_zero_physics_seeds(
    tmp_path: Path,
) -> None:
    db_url = f"sqlite:///{tmp_path / 'asc_core.db'}"
    store = PersistenceStore(db_url, table_prefix="asc_", seed_defaults=False)
    try:
        assert store.table_prefix == "asc_"
        assert store.table_name("sessions") == "asc_sessions"
        assert "017_domain_id_and_safety_audit" in store.applied_migrations()

        with store.connection() as conn:
            cur = conn.cursor()
            cur.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            tables = {str(r[0]) for r in cur.fetchall()}
            cur.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
            indexes = {str(r[0]) for r in cur.fetchall()}

            assert "asc_sessions" in tables
            assert "asc_projects" in tables
            assert "asc_researchers" in tables
            assert "asc_safety_audit" in tables
            assert "asc_auth_sessions" in tables
            assert "asc_schema_migrations" in tables
            assert not any(t.startswith("vpi_") for t in tables)
            assert "idx_asc_safety_audit_session" in indexes
            assert not any(i.startswith("idx_vpi_") for i in indexes)

            sess_cols = {
                str(r[1]) for r in cur.execute("PRAGMA table_info(asc_sessions)").fetchall()
            }
            proj_cols = {
                str(r[1]) for r in cur.execute("PRAGMA table_info(asc_projects)").fetchall()
            }
            assert "domain_id" in sess_cols
            assert "domain_id" in proj_cols

        assert store.list_projects() == []
        assert store.list_researchers(include_inactive=True) == []
    finally:
        store.close()


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_prefix",
    [
        "",
        "VPI_",
        "1bad_",
        "no_trailing",
        "a; DROP TABLE x_",
        "too_long_prefix_name_",
    ],
)
def test_invalid_table_prefix_rejected(tmp_path: Path, bad_prefix: str) -> None:
    with pytest.raises(ValueError, match="Invalid table_prefix"):
        PersistenceStore(
            f"sqlite:///{tmp_path / 'bad.db'}",
            table_prefix=bad_prefix,
            seed_defaults=False,
        )


@pytest.mark.unit
def test_auth_session_store_works_with_custom_table_prefix(tmp_path: Path) -> None:
    store = PersistenceStore(
        f"sqlite:///{tmp_path / 'vibe_auth.db'}",
        table_prefix="vibe_",
        seed_defaults=False,
    )
    try:
        auth_store = AuthSessionStore(store)
        raw_token, _ = auth_store.create_session(
            Principal(user_id="dr_bio", role="admin"), "token"
        )
        principal = auth_store.lookup(raw_token)
        assert principal is not None
        assert principal.user_id == "dr_bio"
        assert principal.role == "admin"

        auth_store.revoke(raw_token)
        assert auth_store.lookup(raw_token) is None
    finally:
        store.close()


@pytest.mark.unit
def test_safety_audit_round_trip(tmp_path: Path) -> None:
    store = PersistenceStore(
        f"sqlite:///{tmp_path / 'safety.db'}",
        table_prefix="asc_",
        seed_defaults=False,
    )
    try:
        aid1 = store.save_safety_audit(
            SafetyAuditRecord(
                session_id="abcdef1234",
                phase="spec_formalization",
                verdict=SafetyVerdict.ALLOW,
                rule_id="bio-01",
                reason="Benign assay",
            )
        )
        aid2 = store.save_safety_audit(
            SafetyAuditRecord(
                session_id="abcdef1234",
                phase="formalize_and_verify",
                verdict=SafetyVerdict.WARN,
                rule_id="bio-02",
                reason="Review required",
            )
        )
        aid3 = store.save_safety_audit(
            SafetyAuditRecord(
                session_id="abcdef1234",
                phase="synthesize_and_publish",
                verdict=SafetyVerdict.BLOCK,
                rule_id="bio-99",
                reason="Restricted synthesis pathway",
            )
        )
        assert len({aid1, aid2, aid3}) == 3

        records = store.list_safety_audits("abcdef1234")
        assert [(r.phase, r.verdict, r.rule_id) for r in records] == [
            ("spec_formalization", SafetyVerdict.ALLOW, "bio-01"),
            ("formalize_and_verify", SafetyVerdict.WARN, "bio-02"),
            ("synthesize_and_publish", SafetyVerdict.BLOCK, "bio-99"),
        ]
        assert store.list_safety_audits("other12345") == []
    finally:
        store.close()


@pytest.mark.unit
def test_domain_agnostic_extraction_and_evidence_dag_dict_round_trip(tmp_path: Path) -> None:
    store = PersistenceStore(
        f"sqlite:///{tmp_path / 'agnostic.db'}",
        table_prefix="asc_",
        seed_defaults=False,
    )
    try:
        proj = store.create_project(title="Generic Bio Project", core_question="Fold protein X")
        ref = store.upsert_project_reference(
            proj.project_id,
            ArxivPaper(
                arxiv_id="pmid:12345",
                title="Protein Study",
                authors=["A. Scientist"],
                published="2025-01-01",
                primary_category="biology",
                summary="Summary",
                url="https://pubmed.ncbi.nlm.nih.gov/12345/",
            ),
        )
        store.save_reference_extraction_dict(
            reference_id=ref.reference_id,
            external_id="pmid:12345",
            source_format="jats_xml",
            payload={"reference_id": ref.reference_id, "claims": ["Claim A"]},
        )
        loaded = store.load_reference_extraction_dict(ref.reference_id)
        assert loaded is not None
        assert loaded["claims"] == ["Claim A"]
        assert loaded["source_format"] == "jats_xml"
        listed = store.list_project_extraction_dicts(proj.project_id)
        assert len(listed) == 1
        assert listed[0]["reference_id"] == ref.reference_id

        dag = {
            "conventions": {"units": "molar"},
            "nodes": {
                "N1": {
                    "lemma_id": "N1",
                    "title": "Step 1",
                    "statement": "Binding affinity check",
                    "depends_on": [],
                    "verification_status": "VERIFIED",
                    "trust_level": "SPEC_VERIFIED",
                    "attempt_count": 1,
                }
            },
        }
        store.save_evidence_dag_dict("sess123456", dag)
        loaded_dag = store.load_evidence_dag_dict("sess123456")
        assert loaded_dag is not None
        assert loaded_dag["conventions"] == {"units": "molar"}
        assert loaded_dag["nodes"]["N1"]["title"] == "Step 1"
        assert store.load_evidence_dag_dict("missing123") is None
    finally:
        store.close()


@pytest.mark.unit
def test_physics_seed_defaults_idempotent_and_respects_deletions(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'idempotent.db'}"
    store1 = PersistenceStore(db_url)
    try:
        assert store1.delete_project("qcd_beta_2loop_caswell", cascade=True) is not None
        assert store1.soft_delete_researcher("scholar_2") is True
    finally:
        store1.close()

    store2 = PersistenceStore(db_url)
    try:
        assert store2.get_project("qcd_beta_2loop_caswell") is None
        active_ids = {r.agent_id for r in store2.list_researchers(include_inactive=False)}
        assert "scholar_2" not in active_ids
        assert store2.get_project("qcd_k_string") is not None
    finally:
        store2.close()


@pytest.mark.unit
def test_fallback_ddl_matches_updated_migration_files() -> None:
    pairs = [
        ("005_researcher_roster.sql", _FALLBACK_ROSTER_DDL),
        ("006_researcher_roles.sql", _FALLBACK_ROLES_DDL),
        ("007_projects.sql", _FALLBACK_PROJECTS_DDL),
        ("009_qcd_vacuum_dark_energy.sql", _FALLBACK_QCD_VACUUM_DE_DDL),
        ("015_tier2_live_projects.sql", _FALLBACK_TIER2_LIVE_PROJECTS_DDL),
        ("017_domain_id_and_safety_audit.sql", _FALLBACK_DOMAIN_ID_AND_SAFETY_AUDIT_DDL),
    ]
    for filename, fallback_ddl in pairs:
        sql_text = (MIGRATIONS_DIR / filename).read_text(encoding="utf-8")
        assert _split_sql_statements(fallback_ddl) == _split_sql_statements(sql_text), filename


@pytest.mark.asyncio
@pytest.mark.unit
async def test_paper_resolver_decoupled_from_arxiv_client_and_extensible() -> None:
    src = Path(paper_resolver.__file__).read_text(encoding="utf-8")
    tree = ast.parse(src)
    top_level_imports = [
        node.module
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and node.module is not None
    ]
    assert "arxiv_client" not in top_level_imports

    async def _fake_pubmed_handler(pmid: str, *, http_client=None) -> ArxivPaper:
        del http_client
        return ArxivPaper(
            arxiv_id=f"pmid:{pmid}",
            title="Synthetic PubMed Paper",
            authors=["B. Researcher"],
            published="2026-01-01",
            primary_category="pubmed",
            summary="Resolved via custom plugin resolver.",
            url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            user_added=True,
        )

    def _match_pubmed(url: str) -> str | None:
        prefix = "https://pubmed.ncbi.nlm.nih.gov/"
        if url.startswith(prefix):
            return url[len(prefix) :].strip("/")
        return None

    paper_resolver.register_url_resolver("pubmed_test", _match_pubmed, _fake_pubmed_handler)
    try:
        resolved = await paper_resolver.resolve_paper_from_url(
            "https://pubmed.ncbi.nlm.nih.gov/99887766/"
        )
        assert resolved.arxiv_id == "pmid:99887766"
        assert resolved.title == "Synthetic PubMed Paper"
    finally:
        paper_resolver._URL_RESOLVERS.pop("pubmed_test", None)
