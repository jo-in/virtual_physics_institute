-- 011: Project-scoped user-pinned reference papers resolved from URLs.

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
