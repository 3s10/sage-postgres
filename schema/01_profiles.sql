-- 01_profiles.sql
-- Tenant isolation boundary with Argon2id-hashed API keys.

CREATE TABLE profiles (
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

CREATE INDEX idx_profiles_api_key_prefix ON profiles(api_key_prefix);
CREATE INDEX idx_profiles_api_key_hash ON profiles USING hash(api_key_hash);

ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE profiles FORCE ROW LEVEL SECURITY;

-- Profile reads only via verify_api_key(); no direct SELECT for sage_app
CREATE POLICY profiles_rls ON profiles
    FOR SELECT
    USING (id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

COMMENT ON TABLE profiles IS 'Tenant isolation boundary. API keys hashed with Argon2id.';
