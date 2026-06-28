-- 07_roles.sql
-- Table, sequence, and function grants. Roles already exist from 00_extensions.sql.
-- Must run AFTER all tables are created (01-06).

-- Table grants for app role
GRANT SELECT, INSERT, UPDATE, DELETE ON nodes TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON edges TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON facts TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON fact_embeddings_384 TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON conversations TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON messages TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON message_attachments TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON feedback TO sage_app;

-- Sequence grants for app role
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO sage_app;

-- Function grants for app role
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO sage_app;

-- Migrator: tenant-scoped writes via set_config + migration_state management
GRANT SELECT, INSERT, UPDATE, DELETE ON nodes TO sage_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON edges TO sage_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON facts TO sage_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON fact_embeddings_384 TO sage_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON conversations TO sage_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON messages TO sage_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON message_attachments TO sage_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON feedback TO sage_migrator;
GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO sage_migrator;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO sage_migrator;
GRANT SELECT ON profiles TO sage_migrator;

-- Revoke direct profiles access (Council Round 8)
REVOKE SELECT ON profiles FROM sage_app;

-- verify_api_key SECURITY DEFINER (Council Round 8: fixed)
-- Returns profile_id + api_key_hash for a given prefix
-- Full Argon2id verification happens in application layer
CREATE OR REPLACE FUNCTION verify_api_key(prefix TEXT)
RETURNS TABLE(profile_id UUID, api_key_hash TEXT) AS $$
BEGIN
    RETURN QUERY
    SELECT p.id, p.api_key_hash
    FROM profiles p
    WHERE p.api_key_prefix = prefix;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp;

ALTER FUNCTION verify_api_key(TEXT) OWNER TO sage_schema_owner;
GRANT EXECUTE ON FUNCTION verify_api_key(TEXT) TO sage_app;

COMMENT ON FUNCTION verify_api_key(TEXT) IS 'Returns profile_id + hash for prefix match. App layer performs Argon2id verification.';

-- Schema owner gets everything
GRANT ALL ON ALL TABLES IN SCHEMA public TO sage_schema_owner;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO sage_schema_owner;
GRANT ALL ON ALL FUNCTIONS IN SCHEMA public TO sage_schema_owner;
