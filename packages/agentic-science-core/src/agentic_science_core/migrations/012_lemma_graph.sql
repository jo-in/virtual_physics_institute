-- 012: Verified lemma DAG nodes and convention registries per session.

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
