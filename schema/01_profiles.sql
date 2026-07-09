-- 01_profiles.sql
-- Tenant isolation boundary with Argon2id-hashed API keys.

CREATE TABLE IF NOT EXISTS profiles (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name TEXT NOT NULL,
    api_key_prefix TEXT NOT NULL,        -- first 16 chars of key for fast lookup
    api_key_hash TEXT NOT NULL,          -- Argon2id hash
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    metadata JSONB DEFAULT '{}',
    UNIQUE(api_key_hash),                -- no duplicate hashes
    UNIQUE(api_key_prefix)               -- fast prefix uniqueness
);

CREATE INDEX IF NOT EXISTS idx_profiles_api_key_prefix ON profiles(api_key_prefix);
CREATE INDEX IF NOT EXISTS idx_profiles_api_key_hash ON profiles USING hash(api_key_hash);

ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
-- ponytail: no FORCE — sage_schema_owner provisions via SECURITY DEFINER without
-- app.current_profile_id; tenant data tables still use FORCE RLS (02–05).
ALTER TABLE profiles OWNER TO sage_schema_owner;


-- Profile reads only via verify_api_key(); no direct SELECT for sage_app
DROP POLICY IF EXISTS profiles_rls ON profiles;
CREATE POLICY profiles_rls ON profiles
    FOR SELECT
    USING (id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

COMMENT ON TABLE profiles IS 'Tenant isolation boundary. API keys hashed with Argon2id.';

-- Profile provisioning bypasses FORCE RLS (used by migrate --create-profile and ops tooling)
CREATE OR REPLACE FUNCTION create_sage_profile(
    p_id UUID,
    p_name TEXT,
    p_api_key_prefix TEXT,
    p_api_key_hash TEXT,
    p_metadata JSONB DEFAULT '{}'::jsonb
) RETURNS UUID AS $$
BEGIN
    INSERT INTO profiles (id, name, api_key_prefix, api_key_hash, metadata)
    VALUES (p_id, p_name, p_api_key_prefix, p_api_key_hash, p_metadata)
    ON CONFLICT (id) DO NOTHING;
    RETURN p_id;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER
SET search_path = public, pg_temp;

ALTER FUNCTION create_sage_profile(UUID, TEXT, TEXT, TEXT, JSONB) OWNER TO sage_schema_owner;

-- Migrator profile lookup without exposing credential columns (H6)
CREATE OR REPLACE FUNCTION lookup_profile_by_name(p_name TEXT)
RETURNS UUID AS $$
    SELECT id FROM profiles WHERE name = p_name LIMIT 1;
$$ LANGUAGE sql SECURITY DEFINER STABLE
SET search_path = public, pg_temp;

CREATE OR REPLACE FUNCTION profile_exists(p_id UUID)
RETURNS BOOLEAN AS $$
    SELECT EXISTS(SELECT 1 FROM profiles WHERE id = p_id);
$$ LANGUAGE sql SECURITY DEFINER STABLE
SET search_path = public, pg_temp;

ALTER FUNCTION lookup_profile_by_name(TEXT) OWNER TO sage_schema_owner;
ALTER FUNCTION profile_exists(UUID) OWNER TO sage_schema_owner;
