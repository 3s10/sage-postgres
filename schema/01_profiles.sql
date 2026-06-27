-- =====================================================
-- 01_profiles.sql
-- SAGE v2.0 PostgreSQL Schema — Profiles Table
-- PRD v1.3: Tenant isolation with RLS + FORCE RLS
-- =====================================================

-- Drop existing objects for clean re-runs (development only)
DROP TABLE IF EXISTS profiles CASCADE;
DROP FUNCTION IF EXISTS verify_api_key(TEXT, TEXT) CASCADE;

-- Profiles: one row per tenant/Hermes profile
-- api_key_hash is NOT readable by sage_app (see 08_functions.sql)
CREATE TABLE IF NOT EXISTS profiles (
    id TEXT PRIMARY KEY DEFAULT 'default',
    api_key_hash TEXT NOT NULL,  -- bcrypt hash of bearer token
    created_at TIMESTAMPTZ DEFAULT NOW(),
    max_memory_mb INTEGER DEFAULT 1024
);

-- Seed default profile (must be inserted after schema creation by schema owner)
-- INSERT INTO profiles (id, api_key_hash) VALUES ('default', '$2b$12$...');

-- Enable and force RLS
ALTER TABLE profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE profiles FORCE ROW LEVEL SECURITY;

-- Policy: each profile can only see its own row
CREATE POLICY profiles_isolation ON profiles
    FOR ALL
    USING (id = current_setting('app.current_profile', true))
    WITH CHECK (id = current_setting('app.current_profile', true));

-- Composite unique index for FK reference from other tables
CREATE UNIQUE INDEX idx_profiles_id ON profiles(id);
