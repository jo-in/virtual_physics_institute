-- 007: Projects (top-level research context) and project-scoped sessions.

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

-- Any pre-existing session without a project goes to an "Unassigned Sessions" project, created only when needed.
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
