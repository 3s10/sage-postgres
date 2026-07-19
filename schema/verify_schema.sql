-- verify_schema.sql — post-deploy sanity checks (run as superuser or schema owner)
\set ON_ERROR_STOP on

SELECT 'extension:vector' AS check,
       EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'vector') AS ok;

SELECT 'table:' || t AS check,
       EXISTS(
           SELECT 1 FROM information_schema.tables
           WHERE table_schema = 'public' AND table_name = t
       ) AS ok
FROM unnest(ARRAY[
    'profiles', 'nodes', 'edges', 'facts', 'fact_embeddings_384',
    'conversations', 'messages', 'message_attachments', 'feedback', 'migration_state',
    'consolidation_state', 'topic_tracks'
]) AS t;

-- Tenant data tables: ENABLE + FORCE (owners cannot bypass)
SELECT 'rls_force:' || c.relname AS check,
       c.relrowsecurity AND c.relforcerowsecurity AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
    'nodes', 'edges', 'facts', 'fact_embeddings_384',
    'conversations', 'messages', 'message_attachments', 'feedback'
  )
ORDER BY c.relname;

-- profiles: ENABLE only — schema owner provisions via SECURITY DEFINER (no FORCE)
SELECT 'rls_enable:profiles' AS check,
       c.relrowsecurity AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relname = 'profiles';

SELECT 'role:sage_migrator' AS check,
       EXISTS(SELECT 1 FROM pg_roles WHERE rolname = 'sage_migrator') AS ok;
