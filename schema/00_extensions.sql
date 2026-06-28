-- 00_extensions.sql
-- Must run FIRST. Creates roles before any table/schema references them.

-- Roles MUST exist before any GRANT/REVOKE in subsequent files
CREATE ROLE sage_app NOLOGIN;
CREATE ROLE sage_schema_owner NOLOGIN;
CREATE ROLE sage_migrator NOLOGIN;
GRANT USAGE ON SCHEMA public TO sage_app;
GRANT USAGE ON SCHEMA public TO sage_schema_owner;
GRANT USAGE ON SCHEMA public TO sage_migrator;

-- Extensions
CREATE EXTENSION IF NOT EXISTS pgvector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
-- pgAudit: requires shared_preload_libraries='pgaudit' in postgresql.conf
-- Run 02_pgaudit.sql AFTER restarting PostgreSQL

COMMENT ON EXTENSION pgvector IS 'Vector similarity search for embeddings';
