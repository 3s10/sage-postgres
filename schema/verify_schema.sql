-- verify_schema.sql — post-deploy sanity checks (run as superuser or schema owner)
\set ON_ERROR_STOP on

SELECT 'extension:pgvector' AS check,
       EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'pgvector') AS ok;

SELECT 'table:' || t AS check,
       EXISTS(
           SELECT 1 FROM information_schema.tables
           WHERE table_schema = 'public' AND table_name = t
       ) AS ok
FROM unnest(ARRAY[
    'profiles', 'nodes', 'edges', 'facts', 'fact_embeddings_384',
    'conversations', 'messages', 'message_attachments', 'feedback', 'migration_state'
]) AS t;

SELECT 'rls_force:' || c.relname AS check,
       c.relrowsecurity AND c.relforcerowsecurity AS ok
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public'
  AND c.relname IN (
    'profiles', 'nodes', 'edges', 'facts', 'fact_embeddings_384',
    'conversations', 'messages', 'message_attachments', 'feedback'
  )
ORDER BY c.relname;

SELECT 'role:sage_migrator' AS check,
       EXISTS(SELECT 1 FROM pg_roles WHERE rolname = 'sage_migrator') AS ok;
