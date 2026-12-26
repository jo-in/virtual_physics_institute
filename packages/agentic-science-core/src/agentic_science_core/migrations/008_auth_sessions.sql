-- 008: Opaque server-side login sessions and short-lived OIDC login transactions.
-- Only SHA-256 hashes of the browser-held secrets are stored, so a database leak cannot be replayed.

CREATE TABLE IF NOT EXISTS vpi_auth_sessions (
    session_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    role TEXT NOT NULL,
    auth_method TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    idle_expires_at TEXT NOT NULL,
    absolute_expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_vpi_auth_sessions_user ON vpi_auth_sessions (user_id);

CREATE TABLE IF NOT EXISTS vpi_oidc_login_state (
    state_hash TEXT PRIMARY KEY,
    nonce TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    binding_hash TEXT NOT NULL,
    next_path TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
