## Summary

Fixes **R7-S1**, a **P0**: the `profiles` column grant omits `id`, so **all three Phase 3 code paths fail** with `permission denied for table profiles`.

Found while running PR #49's integration tests against a live PostgreSQL — the exact gap I flagged as unverified.

## Problem (with example)

`07_roles.sql` revokes SELECT on `profiles` from `sage_app` so it can't read `api_key_hash`. `14_napmem_grants.sql` restores narrow access:

```sql
GRANT SELECT (profile_doc, profile_doc_updated_at) ON profiles TO sage_app, sage_migrator;
```

**That's incomplete.** PostgreSQL checks column privileges against *every* column a statement references — including ones appearing only in a `WHERE` clause. Every Phase 3 query filters by `id`:

```sql
SELECT profile_doc, profile_doc_updated_at FROM profiles WHERE id = $1
--                                                             ^^ not granted
```

Three shipped paths broken:

| Path | Location |
|---|---|
| `GET /api/v1/profile/doc` | `src/sage_mcp_server.py` — `get_profile_doc` |
| worker profile-doc **read** | `src/sage_consolidate.py:512` |
| worker profile-doc **write** | `src/sage_consolidate.py:544` |

### Why this matters

The profile doc is injected into **every agent system prompt**. With this bug:

- the endpoint 500s; the Hermes client catches it, logs one warning, and falls back to its cache — `""` on a fresh process, so **agents silently run with no profile context**
- `refresh_profile_doc()` can neither read nor write, so the doc stays empty forever, and the worker logs the failure and carries on

Phase 3's upper layer is inert in any deployment using `sage_app` — i.e. every deployment following `DEPLOYMENT.md`.

### Why nothing caught it

No test exercised these paths against a real database as `sage_app`. The one existing profile-doc test mocks the HTTP call and is a test *of the failure path*, so the failure looked normal.

**`main` reports 143 passed against a live database with this bug present.**

## Fix

```sql
GRANT SELECT (id) ON profiles TO sage_app, sage_migrator;
```

No application code changes — the queries were right, the grant wasn't.

**Why grant `id` rather than delete the redundant `WHERE`:** RLS alone would scope these correctly, but an explicit tenant filter *plus* RLS is defence in depth and matches every other table in the schema. Dropping the filter would make correctness depend on RLS being enabled and nothing else. `id` is the caller's own tenant UUID — they supply it on every request and RLS already uses it. Nothing new is exposed; `api_key_hash` and `api_key_prefix` stay revoked.

## Files changed

| File | Change |
|---|---|
| `schema/15_profile_id_grant.sql` | **New** — the grant, with the full explanation inline |
| `schema/deploy_schema.sh` | Append to `FILES` |
| `tests/test_profile_doc_grants.py` | **New** — 7 integration tests |
| `docs/napmem/pr-r7-s1-profile-id-grant.md` | **New** — plan + reproduction |

## Tests

**Integration-only by design** — a mocked version would reproduce exactly the blind spot that let this ship.

Three tests cover the broken paths, three assert the security boundary holds, one asserts the *shape* of the grant (a table-wide `GRANT SELECT ON profiles` would make every behavioural test pass while handing the API role every Argon2 hash).

Verified in both directions on a live pgvector instance:

```
WITHOUT the grant:  4 failed, 3 passed
WITH the grant:     7 passed
full suite:       150 passed
```

The 3 passing either way are the security invariants — correct, they must hold in both states.

## How to verify (junior dev)

```bash
docker run -d --name sage-verify -e POSTGRES_PASSWORD=postgres \
    -e POSTGRES_DB=sage_test -p 55432:5432 pgvector/pgvector:pg16
docker cp schema sage-verify:/schema
docker exec sage-verify bash -c \
    "cd /schema && sed -i 's/\r$//' *.sh *.sql && bash deploy_schema.sh 'postgresql://postgres:postgres@localhost/sage_test'"
docker exec sage-verify psql -U postgres -d sage_test -c "ALTER ROLE sage_app WITH LOGIN PASSWORD 'app';"

export SAGE_TEST_DSN="postgresql://sage_app:app@127.0.0.1:55432/sage_test"
export SAGE_SCHEMA_DSN="postgresql://postgres:postgres@127.0.0.1:55432/sage_test"
export SAGE_DSN="$SAGE_TEST_DSN" PYTHONPATH=src

git checkout main && python -m pytest tests/test_profile_doc_grants.py -q   # would fail (file absent — see plan doc for the raw repro)
git checkout fix/profile-id-column-grant && python -m pytest tests -q       # 150 passed
```

Confirm the grant didn't widen:

```bash
docker exec sage-verify psql -U postgres -d sage_test -c \
  "SELECT column_name, privilege_type FROM information_schema.column_privileges
   WHERE grantee='sage_app' AND table_name='profiles' ORDER BY 1,2;"
# exactly: id/SELECT, profile_doc/SELECT+UPDATE, profile_doc_updated_at/SELECT+UPDATE
```

## Deploying to an existing database

Bare `GRANT` — idempotent, instant, no data change, no restart:

```bash
psql "$SAGE_SCHEMA_DSN" -f schema/15_profile_id_grant.sql
```

The profile doc begins populating on the next worker cycle crossing `PROFILE_UPDATE_THRESHOLD`. It won't backfill, but nothing was lost — the source records were always written correctly.

## Definition of done

- [ ] `GET /api/v1/profile/doc` returns 200 as `sage_app` against a live DB
- [ ] Worker read and write paths permitted
- [ ] `api_key_hash`, `api_key_prefix`, `SELECT *` still denied
- [ ] Grant column-scoped; no table-level SELECT
- [ ] Runs in `deploy_schema.sh` on a fresh database
- [ ] Regression tests demonstrably fail without the fix

## Merge order

**First — this blocks #49 and #51**, which fail without it (4 and 2 integration failures). #50, #52 and #53 are unaffected.

## Related docs

- [`docs/napmem/pr-r7-s1-profile-id-grant.md`](docs/napmem/pr-r7-s1-profile-id-grant.md)
