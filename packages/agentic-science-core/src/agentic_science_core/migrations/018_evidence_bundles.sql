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
