-- 06_migration_state.sql
-- Resumable migration checkpoint tracking. Per-profile; migrator write-only.

CREATE TABLE IF NOT EXISTS migration_state (
    profile_id UUID NOT NULL,
    store TEXT NOT NULL,
    version TEXT NOT NULL,
    last_checkpoint TEXT NOT NULL DEFAULT '',
    checksum TEXT,
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (profile_id, store, version)
);

-- sage_app: no access; sage_migrator: read/write during migration
REVOKE ALL ON migration_state FROM sage_app;
REVOKE ALL ON migration_state FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON migration_state TO sage_migrator;

COMMENT ON TABLE migration_state IS 'Per-profile resumable migration checkpoints. last_checkpoint is TEXT for mixed SQLite PK formats.';
