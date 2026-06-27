-- 07_roles.sql
-- Roles, functions, and security grants.

CREATE ROLE sage_schema_owner WITH LOGIN;
CREATE ROLE sage_app WITH LOGIN PASSWORD 'change_me';

GRANT USAGE ON SCHEMA public TO sage_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON nodes, edges, facts, fact_embeddings_384,
    conversations, messages, message_attachments, feedback TO sage_app;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO sage_app;
GRANT SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO sage_app;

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

COMMENT ON FUNCTION verify_api_key IS 'Returns profile_id + hash for prefix match. App layer performs Argon2id verification.';
