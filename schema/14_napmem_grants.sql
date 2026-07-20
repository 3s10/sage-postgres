-- 14_napmem_grants.sql
-- Grants for NapMem tables/columns created after 07_roles.sql (migrations 10–11).
-- Without this file, sage_app cannot use the worker, topic tracks, or profile_doc.

GRANT SELECT, INSERT, UPDATE, DELETE ON consolidation_state TO sage_app, sage_migrator;
GRANT SELECT, INSERT, UPDATE, DELETE ON topic_tracks TO sage_app, sage_migrator;

-- Column-scoped profile doc access (no api_key_hash exposure).
GRANT SELECT (profile_doc, profile_doc_updated_at) ON profiles TO sage_app, sage_migrator;
GRANT UPDATE (profile_doc, profile_doc_updated_at) ON profiles TO sage_app, sage_migrator;

COMMENT ON TABLE consolidation_state IS 'Worker checkpoint; sage_app granted in 14_napmem_grants.sql';
