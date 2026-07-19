-- NapMem storage snapshot (Phase 0). Run: psql "$SAGE_DSN" -f scripts/report_storage.sql

\echo '=== fact composition by type ==='
SELECT fact_type,
       count(*) AS n,
       pg_size_pretty(sum(octet_length(text))::bigint) AS text_bytes
FROM facts
GROUP BY fact_type
ORDER BY count(*) DESC;

\echo '=== table sizes ==='
SELECT pg_size_pretty(pg_total_relation_size('facts')) AS facts_total,
       pg_size_pretty(pg_total_relation_size('fact_embeddings_384')) AS embeddings_total,
       pg_size_pretty(pg_total_relation_size('messages')) AS messages_total,
       pg_size_pretty(pg_total_relation_size('conversations')) AS conversations_total;

\echo '=== agent_memory turns last 7 days (growth denominator) ==='
SELECT count(*) AS turns_last_7d
FROM facts
WHERE fact_type = 'agent_memory'
  AND created_at > NOW() - INTERVAL '7 days';

\echo '=== active facts without embeddings (sanity) ==='
SELECT count(*) AS facts_missing_embedding
FROM facts f
LEFT JOIN fact_embeddings_384 fe ON f.id = fe.fact_id
WHERE fe.fact_id IS NULL;
