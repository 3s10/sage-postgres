-- =====================================================
-- verify_rls.sql
-- Post-deployment validation: confirm RLS isolation works
-- PRD v1.3 §18 Gate 1: Tenant isolation test
-- =====================================================

\echo '=== RLS Verification ==='

-- Check which tables have RLS enabled and forced
\echo ''
\echo '--- Tables with RLS status ---'
SELECT 
    tablename,
    rowsecurity AS rls_enabled,
    forcerowsecurity AS force_rls
FROM pg_tables 
WHERE schemaname = 'public' 
  AND tablename IN (
    'profiles', 'nodes', 'edges', 'facts', 
    'fact_embeddings_384', 'conversations', 'messages', 'feedback'
  )
ORDER BY tablename;

-- Check policies exist
\echo ''
\echo '--- RLS Policies ---'
SELECT 
    tablename,
    policyname,
    permissive,
    roles,
    cmd,
    qual,
    with_check
FROM pg_policies
WHERE schemaname = 'public'
ORDER BY tablename, policyname;

-- Verify FORCE RLS: even table owner must respect RLS
\echo ''
\echo '--- FORCE RLS check ---'
SELECT 
    relname AS table_name,
    relrowsecurity AS rls_enabled,
    relforcerowsecurity AS force_rls
FROM pg_class
WHERE relname IN (
    'profiles', 'nodes', 'edges', 'facts',
    'fact_embeddings_384', 'conversations', 'messages', 'feedback'
)
AND relkind = 'r'
ORDER BY relname;

\echo ''
\echo '=== RLS Verification Complete ==='
\echo 'If any table shows rls_enabled=false or force_rls=false, deployment failed.'
