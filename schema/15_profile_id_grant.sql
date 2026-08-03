-- 15_profile_id_grant.sql
-- Fix R7-S1: complete the column-scoped profiles grant from 14_napmem_grants.sql.
--
-- THE BUG
-- 07_roles.sql does `REVOKE SELECT ON profiles FROM sage_app` (Council Round 8)
-- so the API role cannot read api_key_hash. 14_napmem_grants.sql then restores
-- narrow access for Phase 3:
--
--     GRANT SELECT (profile_doc, profile_doc_updated_at) ON profiles TO sage_app;
--     GRANT UPDATE (profile_doc, profile_doc_updated_at) ON profiles TO sage_app;
--
-- That is not sufficient. PostgreSQL column privileges are checked against
-- EVERY column a statement references -- including columns that appear only in
-- a WHERE clause, never in the result. Every Phase 3 query filters by id:
--
--     SELECT profile_doc, profile_doc_updated_at FROM profiles WHERE id = $1
--                                                                    ^^
-- so all three shipped Phase 3 code paths fail with
-- `permission denied for table profiles`:
--
--   1. GET /api/v1/profile/doc          src/sage_mcp_server.py  (get_profile_doc)
--   2. worker profile-doc read           src/sage_consolidate.py:512
--   3. worker profile-doc write          src/sage_consolidate.py:544
--
-- Effect: the profile doc -- the block injected into EVERY agent system prompt
-- -- can never be read or written by the application role. Phase 3's upper
-- layer is inert in any deployment using sage_app, which is every deployment
-- following DEPLOYMENT.md.
--
-- WHY IT WAS NOT CAUGHT
-- No test exercised /api/v1/profile/doc against a real database as sage_app.
-- The existing client-side test mocks the HTTP call, so it passes regardless.
-- tests/test_profile_doc_grants.py closes that gap.
--
-- THE FIX
-- Grant SELECT on the id column only. This exposes nothing new: id is the
-- caller's own tenant UUID, which they already supply on every request and
-- which RLS already uses to scope their rows. api_key_hash, api_key_prefix and
-- every other column stay revoked -- the security property that motivated the
-- column-scoped grant in the first place is preserved, and
-- tests/test_profile_doc_grants.py asserts it.
--
-- WHY NOT DROP THE WHERE CLAUSE INSTEAD
-- RLS alone would scope these queries correctly, so `WHERE id = $1` is
-- technically redundant. It is kept deliberately: an explicit tenant filter
-- plus RLS is defence in depth, and it matches how every other table in this
-- schema is queried. Removing the filter would make correctness depend on RLS
-- being enabled and nothing else.

GRANT SELECT (id) ON profiles TO sage_app, sage_migrator;

COMMENT ON COLUMN profiles.id IS
    'Tenant UUID. SELECT granted to sage_app in 15_profile_id_grant.sql so '
    'column-scoped profile_doc queries can filter by id (R7-S1).';
