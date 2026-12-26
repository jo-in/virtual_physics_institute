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
