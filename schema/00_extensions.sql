-- 00_extensions.sql
-- Must run FIRST. Creates roles before any table/schema references them.

-- Roles MUST exist before any GRANT/REVOKE in subsequent files.
-- Idempotent: CI (and re-deploys) may have created them already, possibly WITH LOGIN.
DO $$ BEGIN CREATE ROLE sage_app NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE sage_schema_owner NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE sage_migrator NOLOGIN; EXCEPTION WHEN duplicate_object THEN NULL; END $$;
GRANT USAGE ON SCHEMA public TO sage_app;
GRANT USAGE ON SCHEMA public TO sage_schema_owner;
GRANT USAGE ON SCHEMA public TO sage_migrator;

-- Extensions
CREATE EXTENSION IF NOT EXISTS vector;  -- pgvector's extension is named "vector"
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
-- pgAudit: requires shared_preload_libraries='pgaudit' in postgresql.conf
-- Run 02_pgaudit.sql AFTER restarting PostgreSQL

COMMENT ON EXTENSION vector IS 'Vector similarity search for embeddings';
