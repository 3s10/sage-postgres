-- 00_extensions.sql
-- Must run FIRST. Creates roles before any table/schema references them.

-- Roles MUST exist before any GRANT/REVOKE in subsequent files
-- CREATE ROLE has no IF NOT EXISTS, so guard via pg_roles to keep re-runs safe
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sage_app') THEN
        CREATE ROLE sage_app NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sage_schema_owner') THEN
        CREATE ROLE sage_schema_owner NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'sage_migrator') THEN
        CREATE ROLE sage_migrator NOLOGIN;
    END IF;
END
$$;
GRANT USAGE ON SCHEMA public TO sage_app;
GRANT USAGE ON SCHEMA public TO sage_schema_owner;
GRANT USAGE ON SCHEMA public TO sage_migrator;

-- Extensions
CREATE EXTENSION IF NOT EXISTS vector;  -- pgvector extension; named 'vector' in Debian/Ubuntu packaging
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
-- pgAudit: requires shared_preload_libraries='pgaudit' in postgresql.conf
-- Run 02_pgaudit.sql AFTER restarting PostgreSQL

COMMENT ON EXTENSION vector IS 'Vector similarity search for embeddings';
