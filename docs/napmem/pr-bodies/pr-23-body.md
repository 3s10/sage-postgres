## Summary

Fixes **R-S1** and **R-S2** (P0 blockers): `sage_app` can use NapMem tables and profile doc on fresh installs.

## Problem (with example)

`deploy_schema.sh` runs `07_roles.sql` before migrations 10–11 create `consolidation_state` and `topic_tracks`. No follow-up GRANT exists.

```bash
psql "$SAGE_DSN" -c "SELECT 1 FROM consolidation_state LIMIT 1"
# ERROR: permission denied for table consolidation_state
```

Phase 3 also needs `profiles.profile_doc`, but `REVOKE SELECT ON profiles` blocks all columns including doc fields.

## Fix

New migration `schema/14_napmem_grants.sql`:
- Table grants on `consolidation_state`, `topic_tracks`
- Column-scoped SELECT/UPDATE on `profile_doc`, `profile_doc_updated_at` only

## Files changed

| File | Change |
|---|---|
| `schema/14_napmem_grants.sql` | **New** |
| `schema/deploy_schema.sh` | Append migration 14 |
| `tests/gate_01_schema_verify.py` | Verify grants when connected as `sage_app` |
| `docs/napmem/pr-r-s1-schema-grants.md` | Junior-dev verify steps |

## How to verify (junior dev)

```bash
git checkout fix/napmem-schema-grants
createdb sage_grants_test
bash schema/deploy_schema.sh "postgresql://postgres:postgres@localhost/sage_grants_test"

psql "postgresql://sage_app:app@localhost/sage_grants_test" -c "SELECT 1 FROM consolidation_state LIMIT 1"
psql "postgresql://sage_app:app@localhost/sage_grants_test" -c "SELECT api_key_hash FROM profiles LIMIT 1"
# Second command must FAIL

SAGE_DSN=postgresql://sage_app:app@localhost/sage_grants_test python tests/gate_01_schema_verify.py
```

## Production deploy (after merge)

```bash
psql "$SAGE_SCHEMA_DSN" -f schema/14_napmem_grants.sql
```

## Definition of done

- [ ] Fresh deploy grants `sage_app` access to worker + topic tables
- [ ] `profile_doc` readable/writable without full `profiles` SELECT
- [ ] `api_key_hash` still inaccessible to `sage_app`
- [ ] Gate 01 passes when `SAGE_DSN` uses `sage_app`

## Related docs

- [`docs/napmem/pr-r-s1-schema-grants.md`](docs/napmem/pr-r-s1-schema-grants.md)
- [`docs/napmem/FIX_PLAN_R2.md`](docs/napmem/FIX_PLAN_R2.md) — merge **first** in Round 2 train
