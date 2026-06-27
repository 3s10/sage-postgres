-- =====================================================
-- 08_functions.sql
-- SAGE v2.0 PostgreSQL Schema — Security Functions
-- PRD v1.3: SECURITY DEFINER function for API key validation
-- sage_app has NO direct SELECT on profiles; auth only via this function
-- =====================================================

DROP FUNCTION IF EXISTS verify_api_key(TEXT, TEXT) CASCADE;

-- verify_api_key: validates a profile_id + bearer token pair
-- Returns TRUE if token's bcrypt hash matches profiles.api_key_hash
-- SECURITY DEFINER: runs with schema_owner privileges (can read profiles)
-- sage_app has EXECUTE but NOT SELECT on profiles
CREATE FUNCTION verify_api_key(
    p_profile_id TEXT,
    p_key TEXT
) RETURNS BOOLEAN
    SECURITY DEFINER
    SET search_path = public
    AS $$
    SELECT EXISTS (
        SELECT 1 FROM profiles
        WHERE id = p_profile_id
        AND api_key_hash = crypt(p_key, api_key_hash)
    );
    $$ LANGUAGE SQL;

-- Only sage_schema_owner owns this; sage_app can execute
ALTER FUNCTION verify_api_key(TEXT, TEXT) OWNER TO sage_schema_owner;
GRANT EXECUTE ON FUNCTION verify_api_key(TEXT, TEXT) TO sage_app;

-- Convenience: set tenant context (used by application layer after connection checkout)
-- This is NOT a SECURITY DEFINER function — it runs as the caller (sage_app)
-- and only affects the current transaction (SET LOCAL)
DROP FUNCTION IF EXISTS set_tenant_context(TEXT) CASCADE;

CREATE FUNCTION set_tenant_context(
    p_profile_id TEXT
) RETURNS VOID
    AS $$
    BEGIN
        PERFORM set_config('app.current_profile', p_profile_id, true);
    END;
    $$ LANGUAGE plpgsql;

GRANT EXECUTE ON FUNCTION set_tenant_context(TEXT) TO sage_app;

-- Verification queries (run as sage_schema_owner after deployment):
-- SELECT verify_api_key('default', 'test-token');  -- should return FALSE (no such token)
-- SELECT set_tenant_context('default');
-- SELECT current_setting('app.current_profile', true);  -- should return 'default'
