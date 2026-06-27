-- =====================================================
-- 07_roles.sql
-- SAGE v2.0 PostgreSQL Schema — Security Roles & Privileges
-- PRD v1.3: sage_app has NO table ownership, NO BYPASSRLS, NO SELECT on profiles
-- =====================================================

-- Drop and recreate roles (development only — production: ALTER instead)
DROP ROLE IF EXISTS sage_app;
DROP ROLE IF EXISTS sage_schema_owner;

-- Schema owner: owns tables, runs migrations, creates indexes
-- This role is used for initial schema creation and subsequent DDL
CREATE ROLE sage_schema_owner WITH LOGIN PASSWORD 'sage_schema_owner_secret';

-- Grant full schema access
GRANT ALL PRIVILEGES ON SCHEMA public TO sage_schema_owner;

-- Grant table ownership (will be set via ALTER TABLE ... OWNER TO)
-- Default privileges: new objects created by sage_schema_owner are accessible to sage_app
ALTER DEFAULT PRIVILEGES FOR ROLE sage_schema_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO sage_app;
ALTER DEFAULT PRIVILEGES FOR ROLE sage_schema_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO sage_app;
ALTER DEFAULT PRIVILEGES FOR ROLE sage_schema_owner IN SCHEMA public
    GRANT EXECUTE ON FUNCTIONS TO sage_app;

-- Application role: used by Hermes and FastAPI MCP server at runtime
-- NO table ownership, NO BYPASSRLS, NO superuser privileges
CREATE ROLE sage_app WITH LOGIN PASSWORD 'sage_app_secret' NOINHERIT;

-- Grant database connection and schema usage
GRANT CONNECT ON DATABASE sage_memory TO sage_app;
GRANT USAGE ON SCHEMA public TO sage_app;

-- Grant DML on all tables (except profiles — revoked below)
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO sage_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO sage_app;

-- =====================================================
-- CRITICAL: sage_app must NOT read api_key_hash directly
-- This prevents exfiltration of bcrypt hashes if the app role
-- is compromised. Auth validation only via verify_api_key().
-- =====================================================
REVOKE SELECT ON profiles FROM sage_app;

-- Explicit security restrictions (defense in depth)
ALTER ROLE sage_app NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;

-- Note: EXECUTE on verify_api_key() is granted in 08_functions.sql
