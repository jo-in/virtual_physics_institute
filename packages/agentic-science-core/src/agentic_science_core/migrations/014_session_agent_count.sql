-- 014: Persist agent_count on vpi_sessions so list_sessions() avoids fetching/parsing state_json.

ALTER TABLE vpi_sessions ADD COLUMN agent_count INTEGER NOT NULL DEFAULT 6;
