-- 06_migration_state.sql
-- Resumable migration checkpoint tracking. Admin write-only.

CREATE TABLE migration_state (
    store TEXT NOT NULL,
    version TEXT NOT NULL,
    last_checkpoint TEXT NOT NULL DEFAULT '',
    checksum TEXT,
    completed_at TIMESTAMPTZ,
    PRIMARY KEY (store, version)
);

-- sage_app: read checkpoints only; sage_migrator: read/write during migration
REVOKE ALL ON migration_state FROM sage_app;
REVOKE ALL ON migration_state FROM PUBLIC;
GRANT SELECT ON migration_state TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON migration_state TO sage_migrator;

COMMENT ON TABLE migration_state IS 'Resumable migration checkpoint tracking. last_checkpoint is TEXT to accommodate UUID primary keys. Admin write-only.';
