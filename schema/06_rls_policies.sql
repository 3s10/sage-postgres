-- =====================================================
-- 06_rls_policies.sql
-- SAGE v2.0 PostgreSQL Schema — RLS Policy Summary & Verification
-- PRD v1.3: All tables use direct-column comparison (NO correlated subqueries)
-- FORCE ROW LEVEL SECURITY on ALL tenant-scoped tables
-- =====================================================

-- Verify: list all RLS-enabled tables and their policies
-- Run after all schema files: \dt+ shows RLS status

-- Force RLS on all tables (defense in depth: even superusers respect RLS)
-- Note: FORCE RLS was applied in individual table files; this script
-- serves as a verification/safety net

-- Recreate policies with explicit names for clarity
-- (If policies already exist, DROP and recreate — safe for initial deployment)

DROP POLICY IF EXISTS profiles_isolation ON profiles;
CREATE POLICY profiles_isolation ON profiles
    FOR ALL
    USING (id = current_setting('app.current_profile', true))
    WITH CHECK (id = current_setting('app.current_profile', true));

-- Note: individual table policies are defined in their respective files.
-- This file exists for documentation and any cross-table policy needs.

-- Verification query (run as sage_schema_owner):
-- SELECT schemaname, tablename, rowsecurity, forcerowsecurity
-- FROM pg_tables WHERE tablename IN ('profiles', 'nodes', 'edges', 'facts',
--      'fact_embeddings_384', 'conversations', 'messages', 'feedback');
