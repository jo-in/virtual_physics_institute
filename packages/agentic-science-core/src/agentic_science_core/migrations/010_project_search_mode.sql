-- 010: Persist default search_mode per project.

ALTER TABLE vpi_projects ADD COLUMN search_mode TEXT NOT NULL DEFAULT 'mcts';
