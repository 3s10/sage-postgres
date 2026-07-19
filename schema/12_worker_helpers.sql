-- 12_worker_helpers.sql
-- Least-privilege helpers for the consolidation worker (NapMem Phase 2b).
-- sage_app must enumerate profile UUIDs but must not read api_key_hash.

CREATE OR REPLACE FUNCTION list_profile_ids()
RETURNS SETOF UUID
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$ SELECT id FROM profiles ORDER BY id; $$;

REVOKE ALL ON FUNCTION list_profile_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION list_profile_ids() TO sage_app;

COMMENT ON FUNCTION list_profile_ids() IS
  'Returns all profile UUIDs for the consolidation worker; no api_key_hash exposure.';
