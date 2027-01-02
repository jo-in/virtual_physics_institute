"""Unified SQLite (WAL) & PostgreSQL Persistent Event Store and MCTS Checkpoint Repository."""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import weakref
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from .budget import BudgetRecord
from .contracts import SafetyVerdict
from .env import get_env
from .resources import load_bundled_migrations
from .safety import SafetyAuditRecord
from .schemas import (
    DEFAULT_ROSTER,
    AgentProfile,
    ArxivPaper,
    MCTSNodeCheckpoint,
    PhaseId,
    Project,
    SearchMode,
    WorldEvent,
    ZoneId,
)

BASE_DIR = Path(__file__).resolve().parent.parent


def _default_sqlite_path() -> Path:
    data_dir = get_env("DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir).expanduser() / "agentic_science.db"
    return Path.cwd() / "data" / "physics_institute.db"


DEFAULT_SQLITE_PATH = _default_sqlite_path()
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
DEFAULT_DB_POOL_MIN = 2
DEFAULT_DB_POOL_MAX = 10
DEFAULT_TABLE_PREFIX = "vpi_"
_TABLE_PREFIX_RE = re.compile(r"^[a-z][a-z0-9_]{0,15}_$")
_VPI_TABLE_RE = re.compile(r"\b(idx_)?vpi_")

logger = logging.getLogger(__name__)


# Parameter tuples built by the `*_row` helpers and executed by `PersistenceStore.write_rows`.
Row = tuple[Any, ...]


def _db_pool_bounds() -> tuple[int, int]:
    try:
        min_size = max(1, int(get_env("DB_POOL_MIN", str(DEFAULT_DB_POOL_MIN))))
    except ValueError:
        min_size = DEFAULT_DB_POOL_MIN
    try:
        max_size = max(
            min_size,
            int(get_env("DB_POOL_MAX", str(DEFAULT_DB_POOL_MAX))),
        )
    except ValueError:
        max_size = max(DEFAULT_DB_POOL_MAX, min_size)
    return min_size, max_size


def get_session_retention_days() -> int | None:
    """Return configured session retention window in days (ASC_SESSION_RETENTION_DAYS / VPI_SESSION_RETENTION_DAYS)."""
    raw = get_env("SESSION_RETENTION_DAYS", "").strip()
    if not raw:
        return None
    try:
        days = int(raw)
    except ValueError:
        logger.warning("Invalid VPI_SESSION_RETENTION_DAYS=%r; pruning disabled", raw)
        return None
    return days if days > 0 else None


def _split_sql_statements(sql_text: str) -> list[str]:
    """Split a `.sql` migration file into non-empty SQL statements, ignoring `--` comment lines."""
    lines = [ln for ln in sql_text.splitlines() if not ln.lstrip().startswith("--")]
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]


_FALLBACK_INITIAL_DDL = """
CREATE TABLE IF NOT EXISTS vpi_sessions (
    session_id TEXT PRIMARY KEY,
    problem TEXT NOT NULL,
    scenario_key TEXT NOT NULL,
    phase TEXT NOT NULL,
    generation INTEGER NOT NULL,
    max_generations INTEGER NOT NULL,
    budget_per_agent INTEGER NOT NULL,
    search_mode TEXT NOT NULL,
    mcts_rollouts INTEGER NOT NULL,
    exploration_c DOUBLE PRECISION NOT NULL,
    decorrelation_preset TEXT NOT NULL,
    config_json TEXT NOT NULL,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vpi_world_events (
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    phase TEXT NOT NULL,
    generation INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);
CREATE TABLE IF NOT EXISTS vpi_budget_ledger (
    session_id TEXT NOT NULL,
    ledger_seq INTEGER NOT NULL,
    agent_id TEXT NOT NULL,
    call_number INTEGER NOT NULL,
    max_calls INTEGER NOT NULL,
    remaining_calls INTEGER NOT NULL,
    generation INTEGER NOT NULL,
    phase TEXT NOT NULL,
    purpose TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    PRIMARY KEY (session_id, ledger_seq)
);
CREATE TABLE IF NOT EXISTS vpi_mcts_checkpoints (
    node_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    parent_node_id TEXT,
    children_json TEXT NOT NULL,
    branch_label TEXT NOT NULL,
    proposal_id TEXT,
    author_id TEXT,
    author_name TEXT NOT NULL,
    depth INTEGER NOT NULL,
    visits INTEGER NOT NULL,
    total_value DOUBLE PRECISION NOT NULL,
    mean_value DOUBLE PRECISION NOT NULL,
    prior_score DOUBLE PRECISION NOT NULL,
    uct_score DOUBLE PRECISION NOT NULL,
    verification_status TEXT NOT NULL,
    pruned INTEGER NOT NULL,
    is_manual_fork INTEGER NOT NULL,
    fork_directive TEXT NOT NULL,
    blackboard_json TEXT NOT NULL,
    proposal_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, node_id)
);
"""
_FALLBACK_INDEXES_DDL = """
CREATE INDEX IF NOT EXISTS idx_vpi_sessions_updated_at ON vpi_sessions (updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_vpi_world_events_session_seq ON vpi_world_events (session_id, seq);
CREATE INDEX IF NOT EXISTS idx_vpi_budget_ledger_session_seq ON vpi_budget_ledger (session_id, ledger_seq);
CREATE INDEX IF NOT EXISTS idx_vpi_mcts_checkpoints_session_depth ON vpi_mcts_checkpoints (session_id, depth);
"""
_FALLBACK_USAGE_DDL = """
ALTER TABLE vpi_budget_ledger ADD COLUMN prompt_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vpi_budget_ledger ADD COLUMN completion_tokens INTEGER NOT NULL DEFAULT 0;
ALTER TABLE vpi_budget_ledger ADD COLUMN estimated_cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0;
"""
_FALLBACK_OWNER_DDL = """
ALTER TABLE vpi_sessions ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local';
CREATE INDEX IF NOT EXISTS idx_vpi_sessions_owner_updated ON vpi_sessions (owner_id, updated_at DESC);
"""
_FALLBACK_ROSTER_DDL = """
CREATE TABLE IF NOT EXISTS vpi_researchers (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role_title TEXT NOT NULL,
    specialty TEXT NOT NULL,
    home_zone TEXT NOT NULL,
    is_scholar INTEGER NOT NULL DEFAULT 0,
    avatar_color TEXT NOT NULL,
    initials TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vpi_researchers_active ON vpi_researchers (is_active);
"""
_FALLBACK_ROLES_DDL = """
ALTER TABLE vpi_researchers ADD COLUMN role TEXT NOT NULL DEFAULT 'proposer';
"""
_FALLBACK_PROJECTS_DDL = """
CREATE TABLE IF NOT EXISTS vpi_projects (
    project_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    core_question TEXT NOT NULL,
    boundary_conditions TEXT NOT NULL DEFAULT '',
    symmetries TEXT NOT NULL DEFAULT '',
    known_constraints TEXT NOT NULL DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
ALTER TABLE vpi_sessions ADD COLUMN project_id TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_vpi_sessions_project_updated ON vpi_sessions (project_id, updated_at DESC);
INSERT INTO vpi_projects (
    project_id, title, core_question, boundary_conditions, symmetries, known_constraints,
    is_default, created_at, updated_at
)
SELECT
    'legacy',
    'Unassigned Sessions',
    'Sessions created before projects were introduced.',
    '',
    '',
    '',
    0,
    '2026-01-01T00:00:02+00:00',
    '2026-01-01T00:00:02+00:00'
WHERE EXISTS (SELECT 1 FROM vpi_sessions WHERE project_id = '')
ON CONFLICT (project_id) DO NOTHING;
UPDATE vpi_sessions SET project_id = 'legacy' WHERE project_id = '';
"""
_FALLBACK_AUTH_SESSIONS_DDL = """
CREATE TABLE IF NOT EXISTS vpi_auth_sessions (
    session_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    auth_method TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    idle_expires_at TEXT NOT NULL,
    absolute_expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vpi_auth_sessions_user ON vpi_auth_sessions (user_id);
CREATE TABLE IF NOT EXISTS vpi_oidc_login_state (
    state_hash TEXT PRIMARY KEY,
    nonce TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    binding_hash TEXT NOT NULL,
    next_path TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
"""
_FALLBACK_MIGRATION_009_DDL = """
-- 009: Physics default project seed moved to PhysicsDomainPlugin.seed_defaults().
"""
_FALLBACK_PROJECT_SEARCH_MODE_DDL = """
ALTER TABLE vpi_projects ADD COLUMN search_mode TEXT NOT NULL DEFAULT 'mcts';
"""
_FALLBACK_PROJECT_REFERENCES_DDL = """
CREATE TABLE IF NOT EXISTS vpi_project_references (
    reference_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    arxiv_id TEXT NOT NULL,
    title TEXT NOT NULL,
    authors_json TEXT NOT NULL DEFAULT '[]',
    published TEXT NOT NULL DEFAULT '',
    primary_category TEXT NOT NULL DEFAULT 'reference',
    summary TEXT NOT NULL DEFAULT '',
    key_constraint TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (project_id, url)
);
CREATE INDEX IF NOT EXISTS idx_vpi_project_references_project ON vpi_project_references (project_id, created_at DESC);
"""
_FALLBACK_LEMMA_GRAPH_DDL = """
CREATE TABLE IF NOT EXISTS vpi_lemma_graphs (
    session_id TEXT PRIMARY KEY,
    conventions_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vpi_lemma_nodes (
    session_id TEXT NOT NULL,
    lemma_id TEXT NOT NULL,
    title TEXT NOT NULL,
    statement TEXT NOT NULL,
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    exported_expr_name TEXT NOT NULL DEFAULT '',
    latex TEXT NOT NULL DEFAULT '',
    sympy_code TEXT NOT NULL DEFAULT '',
    verification_status TEXT NOT NULL DEFAULT 'PENDING',
    trust_level TEXT NOT NULL DEFAULT 'UNVERIFIED',
    stdout TEXT NOT NULL DEFAULT '',
    stderr TEXT NOT NULL DEFAULT '',
    author_id TEXT NOT NULL DEFAULT '',
    attempt_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, lemma_id)
);

CREATE INDEX IF NOT EXISTS idx_vpi_lemma_nodes_session ON vpi_lemma_nodes (session_id);
"""
_FALLBACK_REFERENCE_EXTRACTIONS_DDL = """
CREATE TABLE IF NOT EXISTS vpi_reference_extractions (
    reference_id TEXT PRIMARY KEY,
    arxiv_id TEXT NOT NULL,
    source_format TEXT NOT NULL DEFAULT 'plain_tex',
    extraction_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vpi_reference_extractions_arxiv ON vpi_reference_extractions (arxiv_id);
"""
_FALLBACK_SESSION_AGENT_COUNT_DDL = """
ALTER TABLE vpi_sessions ADD COLUMN agent_count INTEGER NOT NULL DEFAULT 6;
"""
_FALLBACK_TIER2_LIVE_PROJECTS_DDL = """
-- 015: Add requires_live_llm flag to projects (Tier 2 physics seeds live in PhysicsDomainPlugin.seed_defaults()).

ALTER TABLE vpi_projects ADD COLUMN requires_live_llm INTEGER NOT NULL DEFAULT 0;
"""
_FALLBACK_MCTS_INTRINSIC_VALUE_DDL = """
ALTER TABLE vpi_mcts_checkpoints ADD COLUMN intrinsic_value DOUBLE PRECISION;
"""
_FALLBACK_DOMAIN_ID_AND_SAFETY_AUDIT_DDL = """
-- 017: Add domain_id scoping to sessions/projects and safety_audit table.

ALTER TABLE vpi_sessions ADD COLUMN domain_id TEXT NOT NULL DEFAULT 'physics';
ALTER TABLE vpi_projects ADD COLUMN domain_id TEXT NOT NULL DEFAULT 'physics';

CREATE TABLE IF NOT EXISTS vpi_safety_audit (
    audit_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    phase TEXT NOT NULL,
    verdict TEXT NOT NULL,
    rule_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vpi_safety_audit_session ON vpi_safety_audit (session_id, created_at DESC);
"""
_FALLBACK_EVIDENCE_BUNDLES_DDL = """
-- 018: Persist domain evidence bundles (e.g., VIBE wet-lab / Biomni artifacts).

CREATE TABLE IF NOT EXISTS vpi_evidence_bundles (
    bundle_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL DEFAULT '',
    domain_id TEXT NOT NULL DEFAULT 'vibe',
    source_tool TEXT NOT NULL DEFAULT 'wet_lab',
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vpi_evidence_bundles_session ON vpi_evidence_bundles (session_id, created_at DESC);
"""
_PRUNE_DELETE_STATEMENTS = (
    "DELETE FROM vpi_world_events WHERE session_id = ?",
    "DELETE FROM vpi_budget_ledger WHERE session_id = ?",
    "DELETE FROM vpi_mcts_checkpoints WHERE session_id = ?",
    "DELETE FROM vpi_lemma_nodes WHERE session_id = ?",
    "DELETE FROM vpi_lemma_graphs WHERE session_id = ?",
    "DELETE FROM vpi_safety_audit WHERE session_id = ?",
    "DELETE FROM vpi_evidence_bundles WHERE session_id = ?",
    "DELETE FROM vpi_sessions WHERE session_id = ?",
)


class PersistenceStore:
    """Persists sessions, WorldEvent streams, BudgetGuard ledgers, and MCTS checkpoints to SQLite or PostgreSQL.

    Writes are batched: callers serialize their data into rows with the `*_row` helpers (cheap, no
    I/O, safe on the event-loop thread) and hand them to `write_rows`, which applies everything in
    one transaction and may run on a worker thread. SQLite uses a single long-lived connection
    (WAL pragmas applied once), serialized by an internal lock.
    """

    def __init__(
        self,
        database_url: str | None = None,
        *,
        table_prefix: str | None = None,
        domain_plugin: Any | None = None,
        seed_defaults: bool = True,
    ) -> None:
        raw_url = (
            database_url
            or get_env("DATABASE_URL")
            or os.environ.get("DATABASE_URL")
            or f"sqlite:///{_default_sqlite_path()}"
        ).strip()
        self.database_url = raw_url
        self._domain_plugin = domain_plugin
        self._domain_id: str = (
            domain_plugin.manifest.domain_id if domain_plugin is not None else "physics"
        )
        self._seed_defaults = seed_defaults
        resolved_prefix = (
            table_prefix
            if table_prefix is not None
            else (
                domain_plugin.manifest.table_prefix
                if domain_plugin is not None
                else DEFAULT_TABLE_PREFIX
            )
        )
        if not _TABLE_PREFIX_RE.match(resolved_prefix):
            raise ValueError(
                f"Invalid table_prefix {resolved_prefix!r}; must match {_TABLE_PREFIX_RE.pattern}"
            )
        self.table_prefix = resolved_prefix
        self._lock = threading.RLock()
        self._pg_pool_lock = threading.Lock()
        self._pg_pool: Any = None
        self._sqlite_conn: sqlite3.Connection | None = None

        if raw_url.startswith(("postgresql://", "postgres://")):
            self.backend = "postgresql"
            self.sqlite_path: Path | None = None
            self._init_postgres_pool()
        else:
            self.backend = "sqlite"
            if raw_url.startswith("sqlite:///"):
                path_part = raw_url[len("sqlite:///") :]
            elif raw_url.startswith("sqlite://"):
                path_part = raw_url[len("sqlite://") :]
            else:
                path_part = raw_url
            self.sqlite_path = Path(path_part).resolve()
            self._prepare_sqlite_file(self.sqlite_path)

        self.init_db()

    @staticmethod
    def _prepare_sqlite_file(path: Path) -> None:
        """Create the DB directory (0700 when new) and make the DB file owner-only (0600).

        SQLite gives its `-wal` / `-shm` files the same mode as the main database file.
        """
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        path.chmod(0o600)

    @property
    def _ph(self) -> str:
        return "%s" if self.backend == "postgresql" else "?"

    def describe(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "location": (
                str(self.sqlite_path)
                if self.backend == "sqlite"
                else self._redact_dsn(self.database_url)
            ),
        }

    @staticmethod
    def _redact_dsn(dsn: str) -> str:
        if "@" in dsn and "://" in dsn:
            scheme, rest = dsn.split("://", 1)
            _, host_part = rest.rsplit("@", 1)
            return f"{scheme}://***@{host_part}"
        return dsn

    def _sqlite_connection(self) -> sqlite3.Connection:
        """Open the shared SQLite connection on first use (caller holds `self._lock`)."""
        if self._sqlite_conn is None:
            if self.sqlite_path is None:
                raise RuntimeError("SQLite connection requested for a non-SQLite store")
            # The connection is used from worker threads (`asyncio.to_thread`); `self._lock`
            # guarantees only one thread touches it at a time.
            conn = sqlite3.connect(str(self.sqlite_path), timeout=15.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            self._sqlite_conn = conn
            weakref.finalize(self, conn.close)
        return self._sqlite_conn

    def _init_postgres_pool(self) -> Any:
        """Initialize a psycopg_pool.ConnectionPool lazily when psycopg_pool is installed."""
        with self._pg_pool_lock:
            if self._pg_pool is not None:
                return self._pg_pool
            try:
                from psycopg_pool import ConnectionPool
            except ImportError:
                logger.warning(
                    "psycopg_pool is not installed; falling back to per-operation PostgreSQL connections. "
                    "Install the `postgres` extra for connection pooling."
                )
                return None
            min_size, max_size = _db_pool_bounds()
            pool = ConnectionPool(
                conninfo=self.database_url,
                min_size=min_size,
                max_size=max_size,
                open=True,
                check=ConnectionPool.check_connection,
            )
            self._pg_pool = pool
            weakref.finalize(self, pool.close)
            return pool

    def close(self) -> None:
        """Close the shared SQLite connection and/or PostgreSQL ConnectionPool."""
        with self._lock:
            if self._sqlite_conn is not None:
                self._sqlite_conn.close()
                self._sqlite_conn = None
        with self._pg_pool_lock:
            if self._pg_pool is not None:
                self._pg_pool.close()
                self._pg_pool = None

    def ping(self) -> bool:
        """Return True if the backing SQLite/PostgreSQL store responds to SELECT 1."""
        try:
            with self._connect() as conn:
                cur = conn.cursor()
                cur.execute("SELECT 1")
                cur.fetchone()
            return True
        except Exception:  # noqa: BLE001
            logger.warning("PersistenceStore health ping failed", exc_info=True)
            return False

    @contextmanager
    def _connect(self) -> Iterator[Any]:
        if self.backend == "postgresql":
            # Postgres pool handles thread-safe connection checkouts without acquiring `self._lock`.
            pool = self._pg_pool or self._init_postgres_pool()
            if pool is not None:
                with pool.connection() as conn:
                    try:
                        yield conn
                        conn.commit()
                    except Exception:
                        conn.rollback()
                        raise
                return
            conn = self._open_postgres()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return

        with self._lock:
            conn = self._sqlite_connection()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def connection(self) -> AbstractContextManager[Any]:
        """Transactional DB-API connection (commit on success, rollback on error) for sibling modules."""
        return self._connect()

    def adapt_sql(self, sql: str) -> str:
        """Rewrite `?` placeholders for the active backend (public wrapper of `_q`)."""
        return self._q(sql)

    def _open_postgres(self) -> Any:
        try:
            import psycopg

            return psycopg.connect(self.database_url)
        except ImportError:
            import psycopg2

            return psycopg2.connect(self.database_url)

    def table_name(self, base: str) -> str:
        """Return a prefixed physical table name (e.g., ``table_name('sessions') -> 'vpi_sessions'``)."""
        return f"{self.table_prefix}{base}"

    def _rewrite_prefix(self, sql: str) -> str:
        """Rewrite canonical ``vpi_`` / ``idx_vpi_`` identifiers to ``self.table_prefix`` when non-default."""
        if self.table_prefix == DEFAULT_TABLE_PREFIX:
            return sql
        return _VPI_TABLE_RE.sub(
            lambda m: f"{m.group(1) or ''}{self.table_prefix}",
            sql,
        )

    def _q(self, sql: str) -> str:
        """Rewrite table prefix and `?` placeholders to `%s` when running against PostgreSQL."""
        rewritten = self._rewrite_prefix(sql)
        if self.backend == "postgresql":
            return rewritten.replace("?", "%s")
        return rewritten

    def _load_migration_files(self) -> list[tuple[str, str]]:
        bundled = load_bundled_migrations("agentic_science_core")
        if bundled:
            return bundled + self._domain_extra_migrations()
        if MIGRATIONS_DIR.is_dir():
            files = sorted(MIGRATIONS_DIR.glob("*.sql"))
            if files:
                base = [(p.stem, p.read_text(encoding="utf-8")) for p in files]
                return base + self._domain_extra_migrations()
        base = [
            ("001_initial_schema", _FALLBACK_INITIAL_DDL),
            ("002_indexes", _FALLBACK_INDEXES_DDL),
            ("003_budget_usage_columns", _FALLBACK_USAGE_DDL),
            ("004_session_owner_id", _FALLBACK_OWNER_DDL),
            ("005_researcher_roster", _FALLBACK_ROSTER_DDL),
            ("006_researcher_roles", _FALLBACK_ROLES_DDL),
            ("007_projects", _FALLBACK_PROJECTS_DDL),
            ("008_auth_sessions", _FALLBACK_AUTH_SESSIONS_DDL),
            ("009_qcd_vacuum_dark_energy", _FALLBACK_MIGRATION_009_DDL),
            ("010_project_search_mode", _FALLBACK_PROJECT_SEARCH_MODE_DDL),
            ("011_project_references", _FALLBACK_PROJECT_REFERENCES_DDL),
            ("012_lemma_graph", _FALLBACK_LEMMA_GRAPH_DDL),
            ("013_reference_extractions", _FALLBACK_REFERENCE_EXTRACTIONS_DDL),
            ("014_session_agent_count", _FALLBACK_SESSION_AGENT_COUNT_DDL),
            ("015_tier2_live_projects", _FALLBACK_TIER2_LIVE_PROJECTS_DDL),
            ("016_mcts_intrinsic_value", _FALLBACK_MCTS_INTRINSIC_VALUE_DDL),
            ("017_domain_id_and_safety_audit", _FALLBACK_DOMAIN_ID_AND_SAFETY_AUDIT_DDL),
            ("018_evidence_bundles", _FALLBACK_EVIDENCE_BUNDLES_DDL),
        ]
        return base + self._domain_extra_migrations()

    def _domain_extra_migrations(self) -> list[tuple[str, str]]:
        if self._domain_plugin is not None and hasattr(self._domain_plugin, "extra_migrations"):
            extra = self._domain_plugin.extra_migrations()
            if extra:
                return [(str(v), str(s)) for v, s in extra]
        return []

    def apply_migrations(self) -> list[str]:
        """Apply ordered, idempotent `.sql` migrations tracked in `<prefix>schema_migrations`."""
        applied_now: list[str] = []
        migrations = self._load_migration_files()
        with self._connect() as conn:
            cur = conn.cursor()
            if self.backend == "postgresql":
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (76543210987654321,))
            elif self.backend == "sqlite" and not conn.in_transaction:
                cur.execute("BEGIN IMMEDIATE")
            cur.execute(
                self._rewrite_prefix(
                    """
                    CREATE TABLE IF NOT EXISTS vpi_schema_migrations (
                        version TEXT PRIMARY KEY,
                        applied_at TEXT NOT NULL
                    )
                    """
                )
            )
            cur.execute(self._rewrite_prefix("SELECT version FROM vpi_schema_migrations"))
            existing = {str(r[0]) for r in cur.fetchall()}
            record_sql = self._q(
                """
                INSERT INTO vpi_schema_migrations (version, applied_at)
                VALUES (?, ?)
                ON CONFLICT (version) DO NOTHING
                """
            )
            for version, sql_text in migrations:
                if version in existing:
                    continue
                for stmt in _split_sql_statements(sql_text):
                    cur.execute(self._rewrite_prefix(stmt))
                cur.execute(record_sql, (version, datetime.now(UTC).isoformat()))
                applied_now.append(version)
        return applied_now

    def applied_migrations(self) -> list[str]:
        """Return applied migration versions in sorted order."""
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                self._rewrite_prefix(
                    "SELECT version FROM vpi_schema_migrations ORDER BY version ASC"
                )
            )
            return [str(r[0]) for r in cur.fetchall()]

    def _default_roster(self) -> list[AgentProfile]:
        if self._domain_plugin is not None and hasattr(self._domain_plugin, "default_roster"):
            roster = list(self._domain_plugin.default_roster())
            if roster:
                return roster
        return list(DEFAULT_ROSTER)

    def init_db(self) -> None:
        self.apply_migrations()
        if not self._seed_defaults:
            return
        if self._domain_plugin is not None:
            if hasattr(self._domain_plugin, "seed_defaults"):
                self._domain_plugin.seed_defaults(self)
            return
        if self.table_prefix == DEFAULT_TABLE_PREFIX:
            from .registry import PluginNotFoundError, load_domain_plugin

            try:
                plugin = load_domain_plugin()
            except PluginNotFoundError:
                return
            self._domain_plugin = plugin
            if hasattr(plugin, "seed_defaults"):
                plugin.seed_defaults(self)

    def prune_expired_sessions(
        self,
        max_age_days: int | None = None,
        *,
        include_incomplete: bool = False,
    ) -> int:
        """Delete sessions older than `max_age_days` (default `VPI_SESSION_RETENTION_DAYS`) and child rows."""
        days = max_age_days if max_age_days is not None else get_session_retention_days()
        if days is None or days <= 0:
            return 0
        cutoff = (datetime.now(UTC) - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            cur = conn.cursor()
            if include_incomplete:
                cur.execute(
                    self._q("SELECT session_id FROM vpi_sessions WHERE updated_at < ?"),
                    (cutoff,),
                )
            else:
                cur.execute(
                    self._q(
                        "SELECT session_id FROM vpi_sessions WHERE updated_at < ? AND phase = ?"
                    ),
                    (cutoff, PhaseId.COMPLETED.value),
                )
            expired_ids = [(str(r[0]),) for r in cur.fetchall()]
            if not expired_ids:
                return 0
            for stmt in _PRUNE_DELETE_STATEMENTS:
                cur.executemany(self._q(stmt), expired_ids)
            return len(expired_ids)

    # -----------------------------------------------------------------------
    # Sessions
    # -----------------------------------------------------------------------

    _SQL_UPSERT_SESSION = """
        INSERT INTO vpi_sessions (
            session_id, problem, scenario_key, phase, generation, max_generations,
            budget_per_agent, search_mode, mcts_rollouts, exploration_c,
            decorrelation_preset, config_json, state_json, created_at, updated_at, owner_id,
            project_id, agent_count, domain_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (session_id) DO UPDATE SET
            phase = EXCLUDED.phase,
            generation = EXCLUDED.generation,
            state_json = EXCLUDED.state_json,
            updated_at = EXCLUDED.updated_at,
            owner_id = EXCLUDED.owner_id,
            agent_count = EXCLUDED.agent_count,
            domain_id = EXCLUDED.domain_id
    """
    _SQL_INSERT_EVENT = """
        INSERT INTO vpi_world_events (
            session_id, seq, event_type, phase, generation, timestamp, payload_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (session_id, seq) DO NOTHING
    """
    _SQL_INSERT_LEDGER = """
        INSERT INTO vpi_budget_ledger (
            session_id, ledger_seq, agent_id, call_number, max_calls,
            remaining_calls, generation, phase, purpose, provider, model,
            prompt_tokens, completion_tokens, estimated_cost_usd
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (session_id, ledger_seq) DO UPDATE SET
            prompt_tokens = EXCLUDED.prompt_tokens,
            completion_tokens = EXCLUDED.completion_tokens,
            estimated_cost_usd = EXCLUDED.estimated_cost_usd
    """
    _SQL_UPSERT_NODE = """
        INSERT INTO vpi_mcts_checkpoints (
            node_id, session_id, parent_node_id, children_json, branch_label,
            proposal_id, author_id, author_name, depth, visits, total_value,
            mean_value, prior_score, uct_score, verification_status, pruned,
            is_manual_fork, fork_directive, blackboard_json, proposal_json, created_at,
            intrinsic_value
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (session_id, node_id) DO UPDATE SET
            children_json = EXCLUDED.children_json,
            visits = EXCLUDED.visits,
            total_value = EXCLUDED.total_value,
            mean_value = EXCLUDED.mean_value,
            uct_score = EXCLUDED.uct_score,
            verification_status = EXCLUDED.verification_status,
            pruned = EXCLUDED.pruned,
            blackboard_json = EXCLUDED.blackboard_json,
            proposal_json = EXCLUDED.proposal_json,
            intrinsic_value = EXCLUDED.intrinsic_value
    """

    @staticmethod
    def session_row(
        *,
        session_id: str,
        problem: str,
        scenario_key: str,
        phase: str,
        generation: int,
        max_generations: int,
        budget_per_agent: int,
        search_mode: str,
        mcts_rollouts: int,
        exploration_c: float,
        decorrelation_preset: str,
        redacted_config: dict[str, Any],
        runtime_state: dict[str, Any],
        created_at: str | None = None,
        owner_id: str = "local",
        project_id: str = "",
        agent_count: int | None = None,
        domain_id: str = "physics",
    ) -> Row:
        now = datetime.now(UTC).isoformat()
        agents_obj = runtime_state.get("agents") if isinstance(runtime_state, dict) else None
        resolved_agent_count = (
            int(agent_count)
            if agent_count is not None
            else (
                len(agents_obj)
                if isinstance(agents_obj, (list, dict)) and agents_obj
                else len(DEFAULT_ROSTER)
            )
        )
        return (
            session_id,
            problem,
            scenario_key,
            phase,
            generation,
            max_generations,
            budget_per_agent,
            search_mode,
            mcts_rollouts,
            exploration_c,
            decorrelation_preset,
            json.dumps(redacted_config),
            json.dumps(runtime_state),
            created_at or now,
            now,
            owner_id,
            project_id,
            resolved_agent_count,
            domain_id or "physics",
        )

    @staticmethod
    def event_row(session_id: str, event: WorldEvent) -> Row:
        return (
            session_id,
            event.seq,
            event.event_type,
            event.phase.value,
            event.generation,
            event.timestamp,
            json.dumps(event.payload),
        )

    @staticmethod
    def ledger_row(session_id: str, ledger_seq: int, record: BudgetRecord) -> Row:
        return (
            session_id,
            ledger_seq,
            record.agent_id,
            record.call_number,
            record.max_calls,
            record.remaining_calls,
            record.generation,
            record.phase,
            record.purpose,
            record.provider,
            record.model,
            record.prompt_tokens,
            record.completion_tokens,
            record.estimated_cost_usd,
        )

    @staticmethod
    def node_row(node: MCTSNodeCheckpoint) -> Row:
        return (
            node.node_id,
            node.session_id,
            node.parent_node_id,
            json.dumps(node.children_ids),
            node.branch_label,
            node.proposal_id,
            node.author_id,
            node.author_name,
            node.depth,
            node.visits,
            node.total_value,
            node.mean_value,
            node.prior_score,
            node.uct_score,
            node.verification_status,
            1 if node.pruned else 0,
            1 if node.is_manual_fork else 0,
            node.fork_directive,
            json.dumps(node.blackboard_snapshot),
            json.dumps(node.proposal_snapshot),
            node.created_at,
            node.intrinsic_value,
        )

    def write_rows(
        self,
        *,
        session_row: Row | None = None,
        event_rows: Sequence[Row] = (),
        ledger_rows: Sequence[Row] = (),
        node_rows: Sequence[Row] = (),
    ) -> None:
        """Apply pre-serialized rows in ONE transaction (events, ledger, MCTS nodes, then session)."""
        if session_row is None and not (event_rows or ledger_rows or node_rows):
            return
        with self._connect() as conn:
            cur = conn.cursor()
            if session_row is not None:
                cur.execute(self._q(self._SQL_UPSERT_SESSION), session_row)
            if event_rows:
                cur.executemany(self._q(self._SQL_INSERT_EVENT), list(event_rows))
            if ledger_rows:
                cur.executemany(self._q(self._SQL_INSERT_LEDGER), list(ledger_rows))
            if node_rows:
                cur.executemany(self._q(self._SQL_UPSERT_NODE), list(node_rows))

    def upsert_session(self, **kwargs: Any) -> None:
        kwargs.setdefault("domain_id", self._domain_id)
        self.write_rows(session_row=self.session_row(**kwargs))

    def load_session_record(
        self, session_id: str, *, domain_id: str | None = None
    ) -> dict[str, Any] | None:
        eff_domain = self._domain_id if domain_id is None else domain_id
        if eff_domain and eff_domain != "*":
            sql = self._q(
                """
                SELECT session_id, problem, scenario_key, phase, generation, max_generations,
                       budget_per_agent, search_mode, mcts_rollouts, exploration_c,
                       decorrelation_preset, config_json, state_json, created_at, updated_at,
                       owner_id, project_id, domain_id
                FROM vpi_sessions
                WHERE session_id = ? AND domain_id = ?
                """
            )
            params: tuple[Any, ...] = (session_id, eff_domain)
        else:
            sql = self._q(
                """
                SELECT session_id, problem, scenario_key, phase, generation, max_generations,
                       budget_per_agent, search_mode, mcts_rollouts, exploration_c,
                       decorrelation_preset, config_json, state_json, created_at, updated_at,
                       owner_id, project_id, domain_id
                FROM vpi_sessions
                WHERE session_id = ?
                """
            )
            params = (session_id,)
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            row = cur.fetchone()
            if row is None:
                return None
            return self._row_to_session_dict(row)

    def count_sessions(
        self,
        *,
        owner_id: str | None = None,
        project_id: str | None = None,
        domain_id: str | None = None,
    ) -> int:
        # Only fixed clause fragments are concatenated; every value is a bound parameter.
        clauses: list[str] = []
        params: list[Any] = []
        eff_domain = self._domain_id if domain_id is None else domain_id
        if eff_domain and eff_domain != "*":
            clauses.append("domain_id = ?")
            params.append(eff_domain)
        if owner_id is not None:
            clauses.append("owner_id = ?")
            params.append(owner_id)
        if project_id is not None:
            clauses.append("project_id = ?")
            params.append(project_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        # Only fixed clause fragments are interpolated; all filter values are bound parameters.
        sql = self._q(f"SELECT COUNT(*) FROM vpi_sessions {where}")  # nosec B608
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, tuple(params))
            row = cur.fetchone()
            return int(row[0]) if row else 0

    def list_sessions(
        self,
        limit: int = 30,
        *,
        owner_id: str | None = None,
        project_id: str | None = None,
        domain_id: str | None = None,
    ) -> list[dict[str, Any]]:
        # Only fixed clause fragments are concatenated; every value is a bound parameter.
        clauses: list[str] = []
        params: list[Any] = []
        eff_domain = self._domain_id if domain_id is None else domain_id
        if eff_domain and eff_domain != "*":
            clauses.append("s.domain_id = ?")
            params.append(eff_domain)
        if owner_id is not None:
            clauses.append("s.owner_id = ?")
            params.append(owner_id)
        if project_id is not None:
            clauses.append("s.project_id = ?")
            params.append(project_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = self._q(
            f"""
            SELECT s.session_id, s.problem, s.scenario_key, s.phase, s.generation,
                   s.max_generations, s.budget_per_agent, s.search_mode, s.mcts_rollouts,
                   s.decorrelation_preset, s.created_at, s.updated_at,
                   (SELECT COUNT(*) FROM vpi_budget_ledger b WHERE b.session_id = s.session_id) AS calls_used,
                   (SELECT COUNT(*) FROM vpi_mcts_checkpoints m WHERE m.session_id = s.session_id) AS mcts_nodes,
                   (SELECT COUNT(*) FROM vpi_world_events e WHERE e.session_id = s.session_id) AS event_count,
                   s.owner_id, s.project_id, s.agent_count, s.domain_id
            FROM vpi_sessions s
            {where}
            ORDER BY s.updated_at DESC
            LIMIT ?
            """  # nosec B608
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (*params, limit))
            rows = cur.fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                agent_count = int(r[17]) if r[17] is not None and int(r[17]) > 0 else len(self._default_roster())
                out.append(
                    {
                        "session_id": r[0],
                        "problem": r[1],
                        "scenario_key": r[2],
                        "phase": r[3],
                        "generation": int(r[4]),
                        "max_generations": int(r[5]),
                        "budget_per_agent": int(r[6]),
                        "total_capacity": int(r[6]) * agent_count,
                        "search_mode": r[7],
                        "mcts_rollouts": int(r[8]),
                        "decorrelation_preset": r[9],
                        "created_at": r[10],
                        "updated_at": r[11],
                        "total_calls_used": int(r[12]),
                        "mcts_nodes_count": int(r[13]),
                        "events_count": int(r[14]),
                        "owner_id": str(r[15] or "local"),
                        "project_id": str(r[16] or ""),
                        "domain_id": str(r[18] or "physics") if len(r) > 18 else "physics",
                    }
                )
            return out

    @staticmethod
    def _row_to_session_dict(row: Any) -> dict[str, Any]:
        return {
            "session_id": row[0],
            "problem": row[1],
            "scenario_key": row[2],
            "phase": row[3],
            "generation": int(row[4]),
            "max_generations": int(row[5]),
            "budget_per_agent": int(row[6]),
            "search_mode": row[7],
            "mcts_rollouts": int(row[8]),
            "exploration_c": float(row[9]),
            "decorrelation_preset": row[10],
            "config": json.loads(row[11]),
            "state": json.loads(row[12]),
            "created_at": row[13],
            "updated_at": row[14],
            "owner_id": str(row[15] or "local") if len(row) > 15 else "local",
            "project_id": str(row[16] or "") if len(row) > 16 else "",
            "domain_id": str(row[17] or "physics") if len(row) > 17 else "physics",
        }

    # -----------------------------------------------------------------------
    # WorldEvent Stream
    # -----------------------------------------------------------------------

    def append_event(self, session_id: str, event: WorldEvent) -> None:
        self.write_rows(event_rows=[self.event_row(session_id, event)])

    def load_events(self, session_id: str, after_seq: int = 0) -> list[WorldEvent]:
        sql = self._q(
            """
            SELECT seq, event_type, phase, generation, timestamp, payload_json
            FROM vpi_world_events
            WHERE session_id = ? AND seq > ?
            ORDER BY seq ASC
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (session_id, after_seq))
            rows = cur.fetchall()
            return [
                WorldEvent(
                    seq=int(r[0]),
                    event_type=str(r[1]),
                    phase=PhaseId(str(r[2])),
                    generation=int(r[3]),
                    timestamp=str(r[4]),
                    payload=json.loads(r[5]),
                )
                for r in rows
            ]

    # -----------------------------------------------------------------------
    # BudgetGuard Ledger
    # -----------------------------------------------------------------------

    def append_budget_record(
        self,
        session_id: str,
        ledger_seq: int,
        record: BudgetRecord,
    ) -> None:
        self.write_rows(ledger_rows=[self.ledger_row(session_id, ledger_seq, record)])

    def load_budget_ledger(self, session_id: str) -> list[BudgetRecord]:
        sql = self._q(
            """
            SELECT agent_id, call_number, max_calls, remaining_calls,
                   generation, phase, purpose, provider, model,
                   prompt_tokens, completion_tokens, estimated_cost_usd
            FROM vpi_budget_ledger
            WHERE session_id = ?
            ORDER BY ledger_seq ASC
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (session_id,))
            rows = cur.fetchall()
            return [
                BudgetRecord(
                    agent_id=str(r[0]),
                    call_number=int(r[1]),
                    max_calls=int(r[2]),
                    remaining_calls=int(r[3]),
                    generation=int(r[4]),
                    phase=str(r[5]),
                    purpose=str(r[6]),
                    provider=str(r[7]),
                    model=str(r[8]),
                    prompt_tokens=int(r[9] or 0),
                    completion_tokens=int(r[10] or 0),
                    estimated_cost_usd=float(r[11] or 0.0),
                )
                for r in rows
            ]

    # -----------------------------------------------------------------------
    # MCTS Checkpoints
    # -----------------------------------------------------------------------

    def upsert_mcts_node(self, node: MCTSNodeCheckpoint) -> None:
        self.write_rows(node_rows=[self.node_row(node)])

    def load_mcts_nodes(self, session_id: str) -> list[MCTSNodeCheckpoint]:
        sql = self._q(
            """
            SELECT node_id, session_id, parent_node_id, children_json, branch_label,
                   proposal_id, author_id, author_name, depth, visits, total_value,
                   mean_value, prior_score, uct_score, verification_status, pruned,
                   is_manual_fork, fork_directive, blackboard_json, proposal_json, created_at,
                   intrinsic_value
            FROM vpi_mcts_checkpoints
            WHERE session_id = ?
            ORDER BY depth ASC, created_at ASC
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (session_id,))
            rows = cur.fetchall()
            return [
                MCTSNodeCheckpoint(
                    node_id=str(r[0]),
                    session_id=str(r[1]),
                    parent_node_id=str(r[2]) if r[2] is not None else None,
                    children_ids=json.loads(r[3]),
                    branch_label=str(r[4]),
                    proposal_id=str(r[5]) if r[5] is not None else None,
                    author_id=str(r[6]) if r[6] is not None else None,
                    author_name=str(r[7]),
                    depth=int(r[8]),
                    visits=int(r[9]),
                    total_value=float(r[10]),
                    mean_value=float(r[11]),
                    intrinsic_value=(float(r[21]) if r[21] is not None else None),
                    prior_score=float(r[12]),
                    uct_score=float(r[13]),
                    verification_status=r[14],
                    pruned=bool(r[15]),
                    is_manual_fork=bool(r[16]),
                    fork_directive=str(r[17]),
                    blackboard_snapshot=json.loads(r[18]),
                    proposal_snapshot=json.loads(r[19]),
                    created_at=str(r[20]),
                )
                for r in rows
            ]

    _SQL_LIST_RESEARCHERS_ALL = """
        SELECT agent_id, name, role_title, specialty, home_zone,
               is_scholar, avatar_color, initials, is_default, is_active, role
        FROM vpi_researchers
        ORDER BY is_default DESC, created_at ASC
    """
    _SQL_LIST_RESEARCHERS_ACTIVE = """
        SELECT agent_id, name, role_title, specialty, home_zone,
               is_scholar, avatar_color, initials, is_default, is_active, role
        FROM vpi_researchers
        WHERE is_active = 1
        ORDER BY is_default DESC, created_at ASC
    """

    def list_researchers(self, include_inactive: bool = False) -> list[AgentProfile]:
        """Fetch researchers from `<prefix>researchers`. Defaults to active only."""
        sql = self._q(
            self._SQL_LIST_RESEARCHERS_ALL
            if include_inactive
            else self._SQL_LIST_RESEARCHERS_ACTIVE
        )
        try:
            with self._connect() as conn:
                cur = conn.cursor()
                cur.execute(sql)
                rows = cur.fetchall()
                if not rows:
                    if not self._seed_defaults:
                        return []
                    if self._domain_plugin is not None:
                        return [
                            p
                            for p in self._domain_plugin.default_roster()
                            if include_inactive or p.is_active
                        ]
                    return [p for p in self._default_roster() if include_inactive or p.is_active]
                return [
                    AgentProfile(
                        agent_id=str(r[0]),
                        name=str(r[1]),
                        role_title=str(r[2]),
                        specialty=str(r[3]),
                        home_zone=str(r[4]),
                        is_scholar=bool(r[5]),
                        avatar_color=str(r[6]),
                        initials=str(r[7]),
                        is_default=bool(r[8]),
                        is_active=bool(r[9]),
                        role=str(r[10]),
                    )
                    for r in rows
                ]
        except Exception as exc:
            msg = str(exc).lower()
            if "no such table" in msg or "does not exist" in msg:
                logger.warning("vpi_researchers table not initialized yet; falling back to DEFAULT_ROSTER")
                return [p for p in self._default_roster() if include_inactive or p.is_active]
            raise

    def get_researcher(self, agent_id: str) -> AgentProfile | None:
        """Fetch a single researcher by agent_id."""
        sql = self._q(
            """
            SELECT agent_id, name, role_title, specialty, home_zone,
                   is_scholar, avatar_color, initials, is_default, is_active, role
            FROM vpi_researchers
            WHERE agent_id = ?
            """
        )
        try:
            with self._connect() as conn:
                cur = conn.cursor()
                cur.execute(sql, (agent_id,))
                r = cur.fetchone()
                if not r:
                    return None
                return AgentProfile(
                    agent_id=str(r[0]),
                    name=str(r[1]),
                    role_title=str(r[2]),
                    specialty=str(r[3]),
                    home_zone=str(r[4]),
                    is_scholar=bool(r[5]),
                    avatar_color=str(r[6]),
                    initials=str(r[7]),
                    is_default=bool(r[8]),
                    is_active=bool(r[9]),
                    role=str(r[10]),
                )
        except Exception:
            logger.exception("Failed to fetch researcher %s", agent_id)
            return None

    def upsert_researcher(
        self, profile: AgentProfile, is_default: bool = False
    ) -> AgentProfile:
        """Insert or update a researcher, setting is_active = 1."""
        now = datetime.now(UTC).isoformat()
        sql = self._q(
            """
            INSERT INTO vpi_researchers (
                agent_id, name, role_title, specialty, home_zone,
                is_scholar, avatar_color, initials, is_default, is_active,
                created_at, updated_at, role
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
            ON CONFLICT (agent_id) DO UPDATE SET
                role = EXCLUDED.role,
                name = EXCLUDED.name,
                role_title = EXCLUDED.role_title,
                specialty = EXCLUDED.specialty,
                home_zone = EXCLUDED.home_zone,
                is_scholar = EXCLUDED.is_scholar,
                avatar_color = EXCLUDED.avatar_color,
                initials = EXCLUDED.initials,
                is_active = 1,
                updated_at = EXCLUDED.updated_at
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                sql,
                (
                    profile.agent_id,
                    profile.name,
                    profile.role_title,
                    profile.specialty,
                    profile.home_zone.value if isinstance(profile.home_zone, ZoneId) else str(profile.home_zone),
                    1 if profile.is_scholar else 0,
                    profile.avatar_color,
                    profile.initials,
                    1 if is_default or profile.is_default else 0,
                    now,
                    now,
                    profile.role,
                ),
            )
        return self.get_researcher(profile.agent_id) or profile

    def soft_delete_researcher(self, agent_id: str) -> bool:
        """Soft-deactivates a researcher by setting is_active = 0. No hard deletion."""
        now = datetime.now(UTC).isoformat()
        sql = self._q(
            """
            UPDATE vpi_researchers
            SET is_active = 0, updated_at = ?
            WHERE agent_id = ? AND is_active = 1
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (now, agent_id))
            return cur.rowcount > 0

    def restore_default_roster(self) -> list[AgentProfile]:
        """Reactivates all canonical default researchers and resets their state to active."""
        now = datetime.now(UTC).isoformat()
        sql = self._q(
            """
            UPDATE vpi_researchers
            SET is_active = 1, updated_at = ?
            WHERE is_default = 1
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (now,))
        return self.list_researchers(include_inactive=False)

    # -----------------------------------------------------------------------
    # Projects
    # -----------------------------------------------------------------------

    _PROJECT_COLUMNS = (
        "project_id, title, core_question, boundary_conditions, symmetries, "
        "known_constraints, search_mode, is_default, requires_live_llm, created_at, updated_at, domain_id"
    )

    @staticmethod
    def _parse_search_mode(raw: Any) -> SearchMode:
        val = str(raw or "mcts").strip()
        if val in ("mcts", "beam_search", "sequential_halving", "standard"):
            return cast(SearchMode, val)
        return "mcts"

    @classmethod
    def _row_to_project(cls, r: Any) -> Project:
        return Project(
            project_id=str(r[0]),
            title=str(r[1]),
            core_question=str(r[2]),
            boundary_conditions=str(r[3]),
            symmetries=str(r[4]),
            known_constraints=str(r[5]),
            search_mode=cls._parse_search_mode(r[6]),
            is_default=bool(r[7]),
            requires_live_llm=bool(r[8]),
            created_at=str(r[9]),
            updated_at=str(r[10]),
            domain_id=str(r[11] or "physics") if len(r) > 11 else "physics",
        )

    @staticmethod
    def _new_project_id(title: str) -> str:
        """Readable, collision-resistant id: a slug of the title plus 8 random hex chars."""
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].strip("-") or "project"
        return f"{slug}-{secrets.token_hex(4)}"

    def list_projects(self, *, domain_id: str | None = None) -> list[Project]:
        """All projects for the active domain, oldest first (the seeded defaults come first)."""
        eff_domain = self._domain_id if domain_id is None else domain_id
        if eff_domain and eff_domain != "*":
            # Only fixed column list is interpolated; domain_id is a bound parameter.
            sql = self._q(
                f"SELECT {self._PROJECT_COLUMNS} FROM vpi_projects WHERE domain_id = ? ORDER BY created_at ASC, project_id ASC"  # nosec B608
            )
            params: tuple[Any, ...] = (eff_domain,)
        else:
            sql = self._q(
                f"SELECT {self._PROJECT_COLUMNS} FROM vpi_projects ORDER BY created_at ASC, project_id ASC"  # nosec B608
            )
            params = ()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            return [self._row_to_project(r) for r in cur.fetchall()]

    def get_project(self, project_id: str, *, domain_id: str | None = None) -> Project | None:
        eff_domain = self._domain_id if domain_id is None else domain_id
        if eff_domain and eff_domain != "*":
            # Only fixed column list is interpolated; project_id and domain_id are bound parameters.
            sql = self._q(
                f"SELECT {self._PROJECT_COLUMNS} FROM vpi_projects WHERE project_id = ? AND domain_id = ?"  # nosec B608
            )
            params: tuple[Any, ...] = (project_id, eff_domain)
        else:
            sql = self._q(
                f"SELECT {self._PROJECT_COLUMNS} FROM vpi_projects WHERE project_id = ?"  # nosec B608
            )
            params = (project_id,)
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            row = cur.fetchone()
            return self._row_to_project(row) if row is not None else None

    def create_project(
        self,
        *,
        title: str,
        core_question: str,
        boundary_conditions: str = "",
        symmetries: str = "",
        known_constraints: str = "",
        search_mode: SearchMode = "mcts",
        domain_id: str | None = None,
    ) -> Project:
        now = datetime.now(UTC).isoformat()
        resolved_domain = domain_id or self._domain_id
        sql = self._q(
            """
            INSERT INTO vpi_projects (
                project_id, title, core_question, boundary_conditions, symmetries,
                known_constraints, search_mode, is_default, created_at, updated_at, domain_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
            """
        )
        project_id = self._new_project_id(title)
        with self._connect() as conn:
            conn.cursor().execute(
                sql,
                (
                    project_id,
                    title,
                    core_question,
                    boundary_conditions,
                    symmetries,
                    known_constraints,
                    search_mode,
                    now,
                    now,
                    resolved_domain,
                ),
            )
        created = self.get_project(project_id, domain_id=resolved_domain)
        if created is None:
            raise RuntimeError("Project was not persisted")
        return created

    def update_project_search_mode(
        self, project_id: str, search_mode: SearchMode
    ) -> Project | None:
        """Update the default search_mode for an existing project and return it."""
        now = datetime.now(UTC).isoformat()
        if self._domain_id and self._domain_id != "*":
            sql = self._q(
                """
                UPDATE vpi_projects
                SET search_mode = ?, updated_at = ?
                WHERE project_id = ? AND domain_id = ?
                """
            )
            params: tuple[Any, ...] = (search_mode, now, project_id, self._domain_id)
        else:
            sql = self._q(
                """
                UPDATE vpi_projects
                SET search_mode = ?, updated_at = ?
                WHERE project_id = ?
                """
            )
            params = (search_mode, now, project_id)
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            if cur.rowcount == 0:
                return None
        return self.get_project(project_id)

    def list_project_session_ids(self, project_id: str) -> list[str]:
        """Return all persisted `session_id`s belonging to `project_id`."""
        sql = self._q("SELECT session_id FROM vpi_sessions WHERE project_id = ?")
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (project_id,))
            return [str(r[0]) for r in cur.fetchall()]

    def delete_project(self, project_id: str, *, cascade: bool = False) -> dict[str, Any]:
        """Delete a non-default project, optionally cascading to all dependent artifacts.

        When `cascade=True`, deletes all sessions (events, budgets, MCTS checkpoints, lemma graphs)
        and pinned references/LaTeX extractions belonging to `project_id`.
        When `cascade=False`, preserves existing sessions and non-conflicting references under the
        `legacy` ('Unassigned Sessions') project.
        """
        project = self.get_project(project_id)
        if project is None:
            return {"status": "not_found"}
        if project.is_default:
            return {"status": "default_protected"}

        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                self._q("SELECT session_id FROM vpi_sessions WHERE project_id = ?"),
                (project_id,),
            )
            session_ids = [str(r[0]) for r in cur.fetchall()]
            cur.execute(
                self._q(
                    "SELECT reference_id, url FROM vpi_project_references WHERE project_id = ?"
                ),
                (project_id,),
            )
            ref_rows = [(str(r[0]), str(r[1])) for r in cur.fetchall()]

            if cascade:
                if session_ids:
                    sid_params = [(sid,) for sid in session_ids]
                    for stmt in _PRUNE_DELETE_STATEMENTS:
                        cur.executemany(self._q(stmt), sid_params)
                if ref_rows:
                    cur.executemany(
                        self._q("DELETE FROM vpi_reference_extractions WHERE reference_id = ?"),
                        [(rid,) for rid, _ in ref_rows],
                    )
                    cur.execute(
                        self._q("DELETE FROM vpi_project_references WHERE project_id = ?"),
                        (project_id,),
                    )
                cur.execute(
                    self._q("DELETE FROM vpi_projects WHERE project_id = ?"),
                    (project_id,),
                )
                return {
                    "status": "deleted",
                    "cascade": True,
                    "session_ids": session_ids,
                    "deleted_sessions": len(session_ids),
                    "deleted_references": len(ref_rows),
                    "reassigned_sessions": 0,
                    "reassigned_references": 0,
                }

            if project_id == "legacy" and (session_ids or ref_rows):
                return {"status": "legacy_non_empty"}

            if session_ids or ref_rows:
                cur.execute(
                    self._q(
                        """
                        INSERT INTO vpi_projects (
                            project_id, title, core_question, boundary_conditions, symmetries,
                            known_constraints, search_mode, is_default, created_at, updated_at, domain_id
                        ) VALUES (?, ?, ?, '', '', '', 'mcts', 0, ?, ?, ?)
                        ON CONFLICT (project_id) DO NOTHING
                        """
                    ),
                    (
                        "legacy",
                        "Unassigned Sessions",
                        "Sessions and references preserved from deleted or pre-project runs.",
                        now,
                        now,
                        self._domain_id,
                    ),
                )
            if session_ids:
                cur.execute(
                    self._q("UPDATE vpi_sessions SET project_id = 'legacy' WHERE project_id = ?"),
                    (project_id,),
                )

            reassigned_refs = 0
            if ref_rows:
                cur.execute(
                    self._q("SELECT url FROM vpi_project_references WHERE project_id = 'legacy'")
                )
                existing_legacy_urls = {str(r[0]) for r in cur.fetchall()}
                for rid, url in ref_rows:
                    if url in existing_legacy_urls:
                        cur.execute(
                            self._q("DELETE FROM vpi_project_references WHERE reference_id = ?"),
                            (rid,),
                        )
                        cur.execute(
                            self._q("DELETE FROM vpi_reference_extractions WHERE reference_id = ?"),
                            (rid,),
                        )
                    else:
                        cur.execute(
                            self._q(
                                "UPDATE vpi_project_references SET project_id = 'legacy' WHERE reference_id = ?"
                            ),
                            (rid,),
                        )
                        existing_legacy_urls.add(url)
                        reassigned_refs += 1

            cur.execute(
                self._q("DELETE FROM vpi_projects WHERE project_id = ?"),
                (project_id,),
            )
            return {
                "status": "deleted",
                "cascade": False,
                "session_ids": session_ids,
                "deleted_sessions": 0,
                "deleted_references": 0,
                "reassigned_sessions": len(session_ids),
                "reassigned_references": reassigned_refs,
            }

    # -----------------------------------------------------------------------
    # Project References (URL-pinned papers)
    # -----------------------------------------------------------------------

    @staticmethod
    def _row_to_project_reference(r: Any) -> ArxivPaper:
        try:
            authors = json.loads(str(r[4] or "[]"))
        except json.JSONDecodeError:
            authors = []
        return ArxivPaper(
            reference_id=str(r[0]),
            arxiv_id=str(r[2]),
            title=str(r[3]),
            authors=[str(a) for a in authors] if isinstance(authors, list) else [],
            published=str(r[5]),
            primary_category=str(r[6]),
            summary=str(r[7]),
            key_constraint=str(r[8]),
            url=str(r[9]),
            user_added=True,
        )

    def list_project_references(self, project_id: str) -> list[ArxivPaper]:
        """List user-pinned reference papers for `project_id`, newest first."""
        sql = self._q(
            """
            SELECT reference_id, project_id, arxiv_id, title, authors_json,
                   published, primary_category, summary, key_constraint, url, created_at
            FROM vpi_project_references
            WHERE project_id = ?
            ORDER BY created_at DESC, reference_id ASC
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (project_id,))
            return [self._row_to_project_reference(r) for r in cur.fetchall()]

    def upsert_project_reference(self, project_id: str, paper: ArxivPaper) -> ArxivPaper:
        """Insert or update a user-pinned reference paper for `project_id`."""
        now = datetime.now(UTC).isoformat()
        candidate_ref_id = (paper.reference_id or "").strip() or secrets.token_hex(8)
        upsert_sql = self._q(
            """
            INSERT INTO vpi_project_references (
                reference_id, project_id, arxiv_id, title, authors_json,
                published, primary_category, summary, key_constraint, url, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (project_id, url) DO UPDATE SET
                arxiv_id = excluded.arxiv_id,
                title = excluded.title,
                authors_json = excluded.authors_json,
                published = excluded.published,
                primary_category = excluded.primary_category,
                summary = excluded.summary,
                key_constraint = excluded.key_constraint
            RETURNING reference_id
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                upsert_sql,
                (
                    candidate_ref_id,
                    project_id,
                    paper.arxiv_id,
                    paper.title,
                    json.dumps(paper.authors, ensure_ascii=False),
                    paper.published,
                    paper.primary_category,
                    paper.summary,
                    paper.key_constraint,
                    paper.url,
                    now,
                ),
            )
            row = cur.fetchone()
            ref_id = str(row[0]) if row is not None else candidate_ref_id
        return paper.model_copy(update={"reference_id": ref_id, "user_added": True})

    def delete_project_reference(self, project_id: str, reference_id: str) -> bool:
        """Remove a user-pinned reference paper (and any cached extraction) from `project_id`."""
        ref_sql = self._q(
            "DELETE FROM vpi_project_references WHERE project_id = ? AND reference_id = ?"
        )
        ext_sql = self._q("DELETE FROM vpi_reference_extractions WHERE reference_id = ?")
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(ref_sql, (project_id, reference_id))
            deleted = cur.rowcount > 0
            if deleted:
                cur.execute(ext_sql, (reference_id,))
            return deleted

    def save_safety_audit(self, record: SafetyAuditRecord) -> str:
        """Persist a SafetyPolicyGate audit record and return its generated audit_id."""
        audit_id = f"sa-{secrets.token_hex(8)}"
        sql = self._q(
            """
            INSERT INTO vpi_safety_audit (
                audit_id, session_id, phase, verdict, rule_id, reason, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """
        )
        with self._connect() as conn:
            conn.cursor().execute(
                sql,
                (
                    audit_id,
                    record.session_id,
                    record.phase,
                    record.verdict.value,
                    record.rule_id,
                    record.reason,
                    record.created_at.isoformat(),
                ),
            )
        return audit_id

    def list_safety_audits(self, session_id: str) -> list[SafetyAuditRecord]:
        """Return persisted safety audit records for ``session_id`` ordered oldest-first."""
        sql = self._q(
            """
            SELECT session_id, phase, verdict, rule_id, reason, created_at
            FROM vpi_safety_audit
            WHERE session_id = ?
            ORDER BY created_at ASC, audit_id ASC
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (session_id,))
            rows = cur.fetchall()
        records: list[SafetyAuditRecord] = []
        for r in rows:
            records.append(
                SafetyAuditRecord(
                    session_id=str(r[0]),
                    phase=str(r[1]),
                    verdict=SafetyVerdict(str(r[2])),
                    rule_id=str(r[3] or ""),
                    reason=str(r[4] or ""),
                    created_at=datetime.fromisoformat(str(r[5])),
                )
            )
        return records

    def save_reference_extraction_dict(
        self,
        *,
        reference_id: str,
        external_id: str,
        source_format: str,
        payload: dict[str, Any],
    ) -> None:
        """Domain-agnostic upsert of a reference extraction payload keyed by ``reference_id``."""
        if not reference_id:
            return
        now = datetime.now(UTC).isoformat()
        sql = self._q(
            """
            INSERT INTO vpi_reference_extractions (
                reference_id, arxiv_id, source_format, extraction_json, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (reference_id) DO UPDATE SET
                arxiv_id = excluded.arxiv_id,
                source_format = excluded.source_format,
                extraction_json = excluded.extraction_json,
                updated_at = excluded.updated_at
            """
        )
        with self._connect() as conn:
            conn.cursor().execute(
                sql,
                (
                    reference_id,
                    external_id,
                    source_format,
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )

    def load_reference_extraction_dict(self, reference_id: str) -> dict[str, Any] | None:
        """Domain-agnostic loader for a persisted reference extraction payload."""
        sql = self._q(
            """
            SELECT reference_id, arxiv_id, source_format, extraction_json
            FROM vpi_reference_extractions
            WHERE reference_id = ?
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (reference_id,))
            row = cur.fetchone()
        if row is None:
            return None
        try:
            data = json.loads(str(row[3] or "{}"))
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict):
            return None
        data.setdefault("reference_id", str(row[0]))
        data.setdefault("arxiv_id", str(row[1]))
        data.setdefault("source_format", str(row[2] or "plain_tex"))
        return data

    def list_project_extraction_dicts(self, project_id: str) -> list[dict[str, Any]]:
        """Domain-agnostic list of persisted reference extraction payloads for a project."""
        sql = self._q(
            """
            SELECT e.reference_id, e.arxiv_id, e.source_format, e.extraction_json
            FROM vpi_reference_extractions e
            INNER JOIN vpi_project_references r ON r.reference_id = e.reference_id
            WHERE r.project_id = ?
            ORDER BY r.created_at DESC, e.reference_id ASC
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, (project_id,))
            rows = cur.fetchall()
        results: list[dict[str, Any]] = []
        for row in rows:
            try:
                data = json.loads(str(row[3] or "{}"))
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            data.setdefault("reference_id", str(row[0]))
            data.setdefault("arxiv_id", str(row[1]))
            data.setdefault("source_format", str(row[2] or "plain_tex"))
            results.append(data)
        return results

    def save_reference_extraction(self, extraction: Any) -> None:
        """Upsert a PaperExtraction / BioPaperExtraction payload keyed by `reference_id`."""
        if not extraction.reference_id:
            return
        external_id = str(getattr(extraction, "arxiv_id", "") or getattr(extraction, "identifier", ""))
        source_format = str(
            getattr(extraction, "source_format", "") or getattr(extraction, "source", "structured")
        )
        self.save_reference_extraction_dict(
            reference_id=extraction.reference_id,
            external_id=external_id,
            source_format=source_format,
            payload=extraction.model_dump(mode="json"),
        )

    def load_reference_extraction(self, reference_id: str) -> Any | None:
        """Load a persisted reference extraction by `reference_id`, deserialized via plugin if supported."""
        data = self.load_reference_extraction_dict(reference_id)
        if data is None:
            return None
        deserializer = getattr(self._domain_plugin, "deserialize_reference_extraction", None)
        if callable(deserializer):
            return deserializer(data)
        return data

    def list_project_reference_extractions(self, project_id: str) -> list[Any]:
        """List persisted reference extractions for all pinned references in `project_id`."""
        deserializer = getattr(self._domain_plugin, "deserialize_reference_extraction", None)
        items = self.list_project_extraction_dicts(project_id)
        if callable(deserializer):
            return [deserializer(data) for data in items]
        return items

    # -----------------------------------------------------------------------
    # Verified Lemma Graph / Evidence DAG Persistence (WS-4)
    # -----------------------------------------------------------------------

    def save_evidence_dag_dict(self, session_id: str, dag_data: dict[str, Any]) -> None:
        """Domain-agnostic upsert of a session's evidence DAG (conventions + nodes)."""
        if not session_id:
            return
        now = datetime.now(UTC).isoformat()
        conventions = dag_data.get("conventions", {})
        nodes = dag_data.get("nodes", {})
        upsert_graph_sql = self._q(
            """
            INSERT INTO vpi_lemma_graphs (session_id, conventions_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT (session_id) DO UPDATE SET
                conventions_json = excluded.conventions_json,
                updated_at = excluded.updated_at
            """
        )
        upsert_node_sql = self._q(
            """
            INSERT INTO vpi_lemma_nodes (
                session_id, lemma_id, title, statement, depends_on_json,
                exported_expr_name, latex, sympy_code, verification_status,
                trust_level, stdout, stderr, author_id, attempt_count, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (session_id, lemma_id) DO UPDATE SET
                title = excluded.title,
                statement = excluded.statement,
                depends_on_json = excluded.depends_on_json,
                exported_expr_name = excluded.exported_expr_name,
                latex = excluded.latex,
                sympy_code = excluded.sympy_code,
                verification_status = excluded.verification_status,
                trust_level = excluded.trust_level,
                stdout = excluded.stdout,
                stderr = excluded.stderr,
                author_id = excluded.author_id,
                attempt_count = excluded.attempt_count,
                updated_at = excluded.updated_at
            """
        )
        delete_nodes_sql = self._q("DELETE FROM vpi_lemma_nodes WHERE session_id = ?")
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                upsert_graph_sql,
                (session_id, json.dumps(conventions, ensure_ascii=False), now),
            )
            cur.execute(delete_nodes_sql, (session_id,))
            node_iterable = nodes.values() if isinstance(nodes, dict) else nodes
            for node in node_iterable:
                cur.execute(
                    upsert_node_sql,
                    (
                        session_id,
                        str(node.get("lemma_id") or node.get("step_id") or ""),
                        str(node.get("title", "")),
                        str(node.get("statement", "")),
                        json.dumps(list(node.get("depends_on", [])), ensure_ascii=False),
                        str(node.get("exported_expr_name", "")),
                        str(node.get("latex", "")),
                        str(node.get("sympy_code", "")),
                        str(node.get("verification_status", "PENDING")),
                        str(node.get("trust_level") or node.get("trust_tier") or "UNVERIFIED"),
                        str(node.get("stdout", "")),
                        str(node.get("stderr", "")),
                        str(node.get("author_id", "")),
                        int(node.get("attempt_count", 0)),
                        now,
                    ),
                )

    def load_evidence_dag_dict(self, session_id: str) -> dict[str, Any] | None:
        """Domain-agnostic loader for a session's persisted evidence DAG."""
        graph_sql = self._q(
            "SELECT conventions_json FROM vpi_lemma_graphs WHERE session_id = ?"
        )
        nodes_sql = self._q(
            """
            SELECT lemma_id, title, statement, depends_on_json, exported_expr_name,
                   latex, sympy_code, verification_status, trust_level,
                   stdout, stderr, author_id, attempt_count
            FROM vpi_lemma_nodes
            WHERE session_id = ?
            ORDER BY lemma_id ASC
            """
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(graph_sql, (session_id,))
            grow = cur.fetchone()
            if grow is None:
                return None
            try:
                conv_data = json.loads(str(grow[0])) if grow[0] else {}
            except json.JSONDecodeError:
                conv_data = {}
            cur.execute(nodes_sql, (session_id,))
            node_rows = cur.fetchall()

        nodes: dict[str, dict[str, Any]] = {}
        for r in node_rows:
            try:
                deps = json.loads(str(r[3])) if r[3] else []
            except json.JSONDecodeError:
                deps = []
            lemma_id = str(r[0])
            nodes[lemma_id] = {
                "lemma_id": lemma_id,
                "title": str(r[1]),
                "statement": str(r[2]),
                "depends_on": [str(d) for d in deps] if isinstance(deps, list) else [],
                "exported_expr_name": str(r[4] or ""),
                "latex": str(r[5] or ""),
                "sympy_code": str(r[6] or ""),
                "verification_status": r[7],
                "trust_level": r[8],
                "stdout": str(r[9] or ""),
                "stderr": str(r[10] or ""),
                "author_id": str(r[11] or ""),
                "attempt_count": int(r[12] or 0),
            }
        return {"session_id": session_id, "conventions": conv_data, "nodes": nodes}

    def save_lemma_graph(self, graph: Any) -> None:
        """Upsert a session's ConventionRegistry and LemmaNode rows atomically."""
        if not graph.session_id:
            return
        self.save_evidence_dag_dict(
            graph.session_id,
            {
                "conventions": graph.conventions.model_dump(mode="json"),
                "nodes": {
                    lemma_id: node.model_dump(mode="json")
                    for lemma_id, node in graph.nodes.items()
                },
            },
        )

    def load_lemma_graph(self, session_id: str) -> Any | None:
        """Load a session's persisted evidence DAG (deserialized via plugin if supported)."""
        raw = self.load_evidence_dag_dict(session_id)
        if raw is None:
            return None
        deserializer = getattr(self._domain_plugin, "deserialize_evidence_dag", None)
        if callable(deserializer):
            return deserializer(raw)
        return raw

    # -----------------------------------------------------------------------
    # Domain Evidence Bundles & DBTL Round-2 Session Continuation
    # -----------------------------------------------------------------------

    def save_evidence_bundle(
        self,
        bundle_id: str,
        payload: dict[str, Any],
        *,
        session_id: str = "",
        source_tool: str = "wet_lab",
        domain_id: str | None = None,
    ) -> None:
        """Upsert a domain evidence bundle (e.g., VIBE wet-lab or Biomni artifact)."""
        eff_domain = self._domain_id if domain_id is None else domain_id
        now = datetime.now(UTC).isoformat()
        sql = self._q(
            """
            INSERT INTO vpi_evidence_bundles (
                bundle_id, session_id, domain_id, source_tool, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (bundle_id) DO UPDATE SET
                session_id = excluded.session_id,
                domain_id = excluded.domain_id,
                source_tool = excluded.source_tool,
                payload_json = excluded.payload_json,
                created_at = excluded.created_at
            """
        )
        with self._connect() as conn:
            conn.cursor().execute(
                sql,
                (
                    bundle_id,
                    session_id,
                    eff_domain,
                    source_tool,
                    json.dumps(payload),
                    now,
                ),
            )

    def load_evidence_bundle(
        self, bundle_id: str, *, domain_id: str | None = None
    ) -> dict[str, Any] | None:
        """Load a persisted domain evidence bundle by `bundle_id`, scoped by `domain_id`."""
        eff_domain = self._domain_id if domain_id is None else domain_id
        if eff_domain and eff_domain != "*":
            sql = self._q(
                """
                SELECT bundle_id, session_id, domain_id, source_tool, payload_json, created_at
                FROM vpi_evidence_bundles
                WHERE bundle_id = ? AND domain_id = ?
                """
            )
            params: tuple[Any, ...] = (bundle_id, eff_domain)
        else:
            sql = self._q(
                """
                SELECT bundle_id, session_id, domain_id, source_tool, payload_json, created_at
                FROM vpi_evidence_bundles
                WHERE bundle_id = ?
                """
            )
            params = (bundle_id,)
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            row = cur.fetchone()
        if row is None:
            return None
        return {
            "bundle_id": str(row[0]),
            "session_id": str(row[1] or ""),
            "domain_id": str(row[2] or self._domain_id),
            "source_tool": str(row[3] or "wet_lab"),
            "payload": json.loads(row[4]),
            "created_at": str(row[5]),
        }

    def list_evidence_bundles(
        self, session_id: str = "", *, domain_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """List persisted evidence bundles, optionally filtered by `session_id` and `domain_id`."""
        capped = max(1, min(200, int(limit)))
        eff_domain = self._domain_id if domain_id is None else domain_id
        clauses: list[str] = []
        params_list: list[Any] = []
        if session_id:
            clauses.append("session_id = ?")
            params_list.append(session_id)
        if eff_domain and eff_domain != "*":
            clauses.append("domain_id = ?")
            params_list.append(eff_domain)
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params_list.append(capped)
        # Clauses are static column filters with parameterized values.
        sql = self._q(
            f"""
            SELECT bundle_id, session_id, domain_id, source_tool, payload_json, created_at
            FROM vpi_evidence_bundles
            {where_sql}
            ORDER BY created_at DESC, bundle_id ASC
            LIMIT ?
            """  # nosec B608
        )
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(sql, tuple(params_list))
            rows = cur.fetchall()
        return [
            {
                "bundle_id": str(r[0]),
                "session_id": str(r[1] or ""),
                "domain_id": str(r[2] or self._domain_id),
                "source_tool": str(r[3] or "wet_lab"),
                "payload": json.loads(r[4]),
                "created_at": str(r[5]),
            }
            for r in rows
        ]

    def update_session_state_json(
        self,
        session_id: str,
        state_updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Atomically merge `state_updates` into a persisted session's `state_json`."""
        select_tail = " FOR UPDATE" if self.backend == "postgresql" else ""
        # Static SQL suffix (" FOR UPDATE" on PostgreSQL only).
        select_sql = self._q(
            f"SELECT state_json FROM vpi_sessions WHERE session_id = ?{select_tail}"  # nosec B608
        )
        update_sql = self._q(
            """
            UPDATE vpi_sessions
            SET state_json = ?, updated_at = ?
            WHERE session_id = ?
            """
        )
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(select_sql, (session_id,))
            row = cur.fetchone()
            if row is None:
                return None
            state = dict(json.loads(row[0]) or {})
            state.update(state_updates)
            cur.execute(update_sql, (json.dumps(state), now, session_id))
        return state

    def create_round2_session_record(
        self,
        prior_session_id: str,
        *,
        redesign_prompt: str,
        updated_constraint_spec: dict[str, Any] | None = None,
        outcome_id: str = "",
        owner_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Create and persist a linked DBTL Round-2 session seeded from a prior session and redesign prompt."""
        prior = self.load_session_record(prior_session_id, domain_id="*")
        if prior is None:
            return None
        prior_state = dict(prior.get("state") or {})
        prev_round = int(prior_state.get("dbtl_round_number") or 1)
        next_round = prev_round + 1
        new_session_id = f"r{next_round}-{secrets.token_hex(6)}"

        directives = [str(d) for d in (prior_state.get("directives") or []) if str(d).strip()]
        if redesign_prompt.strip():
            directives.append(redesign_prompt.strip())

        next_spec = (
            updated_constraint_spec
            if updated_constraint_spec is not None
            else prior_state.get("constraint_spec")
        )
        next_state: dict[str, Any] = {
            "directives": directives,
            "constraint_spec": next_spec,
            "papers": prior_state.get("papers") or [],
            "parent_session_id": prior_session_id,
            "parent_outcome_id": outcome_id,
            "dbtl_round_number": next_round,
            "redesign_prompt": redesign_prompt.strip(),
        }
        self.upsert_session(
            session_id=new_session_id,
            problem=str(prior.get("problem") or ""),
            scenario_key=str(prior.get("scenario_key") or "custom"),
            phase="spec_formalization",
            generation=0,
            max_generations=int(prior.get("max_generations") or 2),
            budget_per_agent=int(prior.get("budget_per_agent") or 3),
            search_mode=str(prior.get("search_mode") or "mcts"),
            mcts_rollouts=int(prior.get("mcts_rollouts") or 6),
            exploration_c=float(prior.get("exploration_c") or 1.41),
            decorrelation_preset=str(prior.get("decorrelation_preset") or "none"),
            redacted_config=dict(prior.get("config") or {}),
            runtime_state=next_state,
            owner_id=owner_id if owner_id is not None else str(prior.get("owner_id") or "local"),
            project_id=str(prior.get("project_id") or ""),
            domain_id=str(prior.get("domain_id") or self._domain_id),
        )
        return {
            "session_id": new_session_id,
            "parent_session_id": prior_session_id,
            "parent_outcome_id": outcome_id,
            "dbtl_round_number": next_round,
            "phase": "spec_formalization",
            "project_id": str(prior.get("project_id") or ""),
            "domain_id": str(prior.get("domain_id") or self._domain_id),
        }
