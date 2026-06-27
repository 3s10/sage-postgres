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

-- Admin only: revoke all from sage_app, grant SELECT for resume reads
REVOKE ALL ON migration_state FROM sage_app;
GRANT SELECT ON migration_state TO sage_app;

COMMENT ON TABLE migration_state IS 'Resumable migration checkpoint tracking. last_checkpoint is TEXT to accommodate UUID primary keys. Admin write-only.';
