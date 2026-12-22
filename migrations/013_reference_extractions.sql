-- 013: Extracted LaTeX equations, conventions, and tables for pinned reference papers.

CREATE TABLE IF NOT EXISTS vpi_reference_extractions (
    reference_id TEXT PRIMARY KEY,
    arxiv_id TEXT NOT NULL,
    source_format TEXT NOT NULL DEFAULT 'plain_tex',
    extraction_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vpi_reference_extractions_arxiv ON vpi_reference_extractions (arxiv_id);
