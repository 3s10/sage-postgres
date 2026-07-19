# Fix R-S1 / R-S2: NapMem table grants for sage_app

**Issue IDs:** R-S1, R-S2  
**Priority:** P0  
**Branch:** `fix/napmem-schema-grants`

## Problem

Migrations `10_records.sql` and `11_tracks.sql` create `consolidation_state` and
`topic_tracks` **after** `07_roles.sql` grants run. There is no follow-up GRANT,
so `sage_app` gets `permission denied` on a fresh `deploy_schema.sh` install.

Phase 3 also reads/writes `profiles.profile_doc`, but `sage_app` has
`REVOKE SELECT ON profiles` — only column-scoped grants fix this without
exposing `api_key_hash`.

## What this PR changes

| File | Change |
|---|---|
| `schema/14_napmem_grants.sql` | **New** — GRANT on NapMem tables + profile_doc columns |
| `schema/deploy_schema.sh` | Append `14_napmem_grants.sql` |
| `tests/gate_01_schema_verify.py` | When connected as `sage_app`, verify grants |

## How to verify (junior dev)

```bash
# Fresh database
createdb sage_grants_test
bash schema/deploy_schema.sh "postgresql://postgres:postgres@localhost/sage_grants_test"

# As sage_app — must succeed (not permission denied)
psql "postgresql://sage_app:app@localhost/sage_grants_test" -c "SELECT 1 FROM consolidation_state LIMIT 1"
psql "postgresql://sage_app:app@localhost/sage_grants_test" -c "SELECT profile_doc FROM profiles LIMIT 0"

# api_key_hash must still be blocked
psql "postgresql://sage_app:app@localhost/sage_grants_test" -c "SELECT api_key_hash FROM profiles LIMIT 1"
# Expect: ERROR permission denied

SAGE_DSN=postgresql://sage_app:app@localhost/sage_grants_test python tests/gate_01_schema_verify.py
```

## Definition of done

- [ ] Fresh deploy grants `sage_app` access to worker + topic tables
- [ ] `profile_doc` readable/writable without full `profiles` SELECT
- [ ] `api_key_hash` still inaccessible to `sage_app`
- [ ] Gate 01 passes when `SAGE_DSN` uses `sage_app`
