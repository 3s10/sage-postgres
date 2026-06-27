-- 02_pgaudit.sql
-- Run AFTER PostgreSQL restart with shared_preload_libraries='pgaudit' in postgresql.conf

CREATE EXTENSION IF NOT EXISTS pgaudit;

-- Configure pgAudit to log all writes
ALTER SYSTEM SET pgaudit.log = 'write, ddl';
SELECT pg_reload_conf();
