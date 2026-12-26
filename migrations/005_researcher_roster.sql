-- 005: Persistent Researcher Roster with Soft Deletion and Default Restoration Tracking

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
