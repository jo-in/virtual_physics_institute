-- 001: Initial Virtual Physics Institute schema (SQLite & PostgreSQL compatible)

CREATE TABLE IF NOT EXISTS vpi_sessions (
    session_id TEXT PRIMARY KEY,
    problem TEXT NOT NULL,
    scenario_key TEXT NOT NULL,
    phase TEXT NOT NULL,
    generation INTEGER NOT NULL,
    max_generations INTEGER NOT NULL,
    budget_per_agent INTEGER NOT NULL,
    search_mode TEXT NOT NULL,
    mcts_rollouts INTEGER NOT NULL,
    exploration_c DOUBLE PRECISION NOT NULL,
    decorrelation_preset TEXT NOT NULL,
    config_json TEXT NOT NULL,
    state_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vpi_world_events (
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    phase TEXT NOT NULL,
    generation INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (session_id, seq)
);

CREATE TABLE IF NOT EXISTS vpi_budget_ledger (
    session_id TEXT NOT NULL,
    ledger_seq INTEGER NOT NULL,
    agent_id TEXT NOT NULL,
    call_number INTEGER NOT NULL,
    max_calls INTEGER NOT NULL,
    remaining_calls INTEGER NOT NULL,
    generation INTEGER NOT NULL,
    phase TEXT NOT NULL,
    purpose TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    PRIMARY KEY (session_id, ledger_seq)
);

CREATE TABLE IF NOT EXISTS vpi_mcts_checkpoints (
    node_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    parent_node_id TEXT,
    children_json TEXT NOT NULL,
    branch_label TEXT NOT NULL,
    proposal_id TEXT,
    author_id TEXT,
    author_name TEXT NOT NULL,
    depth INTEGER NOT NULL,
    visits INTEGER NOT NULL,
    total_value DOUBLE PRECISION NOT NULL,
    mean_value DOUBLE PRECISION NOT NULL,
    prior_score DOUBLE PRECISION NOT NULL,
    uct_score DOUBLE PRECISION NOT NULL,
    verification_status TEXT NOT NULL,
    pruned INTEGER NOT NULL,
    is_manual_fork INTEGER NOT NULL,
    fork_directive TEXT NOT NULL,
    blackboard_json TEXT NOT NULL,
    proposal_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (session_id, node_id)
);
