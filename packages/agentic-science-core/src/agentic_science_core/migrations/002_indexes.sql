-- 002: Query performance & session lookup indexes

CREATE INDEX IF NOT EXISTS idx_vpi_sessions_updated_at
    ON vpi_sessions (updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_vpi_world_events_session_seq
    ON vpi_world_events (session_id, seq);

CREATE INDEX IF NOT EXISTS idx_vpi_budget_ledger_session_seq
    ON vpi_budget_ledger (session_id, ledger_seq);

CREATE INDEX IF NOT EXISTS idx_vpi_mcts_checkpoints_session_depth
    ON vpi_mcts_checkpoints (session_id, depth);
