-- 004: Add owner_id column and index on vpi_sessions for multi-tenant ownership

ALTER TABLE vpi_sessions ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local';

CREATE INDEX IF NOT EXISTS idx_vpi_sessions_owner_updated
    ON vpi_sessions (owner_id, updated_at DESC);
