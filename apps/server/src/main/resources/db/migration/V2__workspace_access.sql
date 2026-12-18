CREATE TABLE IF NOT EXISTS workspace_sessions (
    token_hash varchar(64) PRIMARY KEY,
    username varchar(32) NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_workspace_sessions_expires_at ON workspace_sessions (expires_at);

CREATE TABLE IF NOT EXISTS driver_assignments (
    username varchar(32) PRIMARY KEY,
    run_id varchar(80) NOT NULL REFERENCES runs (id)
);
