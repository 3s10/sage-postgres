-- 00_extensions.sql
-- Must run first. Requires PostgreSQL restart if pgAudit not in shared_preload_libraries.

CREATE EXTENSION IF NOT EXISTS pgvector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
-- pgAudit is loaded via shared_preload_libraries in postgresql.conf
-- CREATE EXTENSION pgaudit; -- run after restart

COMMENT ON EXTENSION pgvector IS 'Vector similarity search for embeddings';
