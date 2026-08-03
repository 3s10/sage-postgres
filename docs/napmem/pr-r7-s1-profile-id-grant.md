# Fix R7-S1: `profiles` column grant omits `id`, breaking all of Phase 3

**Issue ID:** R7-S1
**Priority:** **P0 — Phase 3 is inert in production**
**Branch:** `fix/profile-id-column-grant`
**Found:** while running PR #49's integration tests against a live PostgreSQL

## Problem

`07_roles.sql` revokes SELECT on `profiles` from `sage_app` (Council Round 8) so the API role
cannot read `api_key_hash`. `14_napmem_grants.sql` then restores narrow access for Phase 3:

```sql
GRANT SELECT (profile_doc, profile_doc_updated_at) ON profiles TO sage_app, sage_migrator;
GRANT UPDATE (profile_doc, profile_doc_updated_at) ON profiles TO sage_app, sage_migrator;
```

**That grant is incomplete.** PostgreSQL checks column privileges against *every* column a
statement references — including columns that appear only in a `WHERE` clause and never in the
result set. Every Phase 3 query filters by `id`:

```sql
SELECT profile_doc, profile_doc_updated_at FROM profiles WHERE id = $1
--                                                             ^^ not granted
```

So all three shipped Phase 3 code paths fail with `permission denied for table profiles`:

| # | Path | Location |
|---|---|---|
| 1 | `GET /api/v1/profile/doc` | `src/sage_mcp_server.py` — `get_profile_doc` |
| 2 | worker profile-doc **read** | `src/sage_consolidate.py:512` |
| 3 | worker profile-doc **write** | `src/sage_consolidate.py:544` |

### Impact

**The profile doc is the block injected into every agent system prompt.** With this bug:

- `GET /api/v1/profile/doc` returns 500 `{"detail": "Service unavailable"}`
- The bundled Hermes client catches that, logs one warning, and falls back to its cached
  value — which is `""` on a fresh process. **Agents silently run with no profile context.**
- `refresh_profile_doc()` cannot read the old doc or write a new one, so the doc stays empty
  forever. The worker logs the failure and continues, so nothing looks broken.

Phase 3's entire upper layer is inert in any deployment using `sage_app` — which is every
deployment following `DEPLOYMENT.md`.

### Why it was not caught

No test exercised these paths against a real database as `sage_app`. The one existing
profile-doc test (`test_profile_doc_failure_degrades_silently`) is a **client-side** test that
mocks the HTTP call, so it passes whether the endpoint works or not — it is in fact a test *of*
the failure path, which is why the failure looked normal.

The full suite reports **143 passed** on `main` against a live database with this bug present.

## What this PR changes

| File | Change |
|---|---|
| `schema/15_profile_id_grant.sql` | **New** — `GRANT SELECT (id) ON profiles TO sage_app, sage_migrator` |
| `schema/deploy_schema.sh` | Append `15_profile_id_grant.sql` to `FILES` |
| `tests/test_profile_doc_grants.py` | **New** — 7 integration tests |

No application code changes. The queries were correct; the grant was not.

### Why grant `id` rather than drop the `WHERE`

RLS alone scopes these queries correctly, so `WHERE id = $1` is technically redundant and
deleting it would also fix the bug with no schema change.

It is kept deliberately. An explicit tenant filter **plus** RLS is defence in depth, and it
matches how every other table in this schema is queried. Removing the filter would make
correctness depend on RLS being enabled and nothing else — a worse trade than granting SELECT on
a column the caller already knows.

`id` is the caller's own tenant UUID. They supply it on every request; RLS already uses it to
scope their rows. Granting SELECT on it exposes nothing new, and `api_key_hash`,
`api_key_prefix` and every other column stay revoked.

## Tests

`tests/test_profile_doc_grants.py` is **integration-only by design**. A mocked version would
reproduce exactly the blind spot that let this ship.

Three tests cover the broken paths, three assert the security boundary is unchanged, and one
asserts the *shape* of the grant — because a table-wide `GRANT SELECT ON profiles` would make
every behavioural test pass while handing the API role every Argon2 hash in the system.

Verified failing before the fix and passing after:

```
WITHOUT the grant:  4 failed, 3 passed
WITH the grant:     7 passed
```

The 3 that pass either way are the security invariants (`api_key_hash` denied, `api_key_prefix`
denied, `SELECT *` denied) — correct, they must hold in both states.

## How to verify (junior dev)

### 1. Reproduce the bug on `main`

```bash
docker run -d --name sage-verify -e POSTGRES_PASSWORD=postgres \
    -e POSTGRES_DB=sage_test -p 55432:5432 pgvector/pgvector:pg16
docker cp schema sage-verify:/schema
docker exec sage-verify bash -c \
    "cd /schema && sed -i 's/\r$//' *.sh *.sql && bash deploy_schema.sh 'postgresql://postgres:postgres@localhost/sage_test'"
docker exec sage-verify psql -U postgres -d sage_test \
    -c "ALTER ROLE sage_app WITH LOGIN PASSWORD 'app';"

git checkout main
export SAGE_TEST_DSN="postgresql://sage_app:app@127.0.0.1:55432/sage_test"
export SAGE_SCHEMA_DSN="postgresql://postgres:postgres@127.0.0.1:55432/sage_test"
export SAGE_DSN="$SAGE_TEST_DSN" PYTHONPATH=src

python - <<'PY'
import asyncio, asyncpg, os, uuid
async def main():
    c = await asyncpg.connect(os.environ["SAGE_TEST_DSN"])
    await c.execute("SELECT set_config('app.current_profile_id',$1,false)", str(uuid.uuid4()))
    await c.fetch("SELECT profile_doc FROM profiles WHERE id = $1", uuid.uuid4())
asyncio.run(main())
PY
# Expect: asyncpg.exceptions.InsufficientPrivilegeError: permission denied for table profiles
```

### 2. Apply the fix and confirm

```bash
git checkout fix/profile-id-column-grant
docker cp schema sage-verify:/schema
docker exec sage-verify bash -c \
    "cd /schema && sed -i 's/\r$//' *.sql && psql 'postgresql://postgres:postgres@localhost/sage_test' -f 15_profile_id_grant.sql"

python -m pytest tests/test_profile_doc_grants.py -v   # 7 passed
python -m pytest tests -q                              # 150 passed
```

### 3. Confirm the grant did not widen

```bash
docker exec sage-verify psql -U postgres -d sage_test -c \
  "SELECT column_name, privilege_type FROM information_schema.column_privileges
   WHERE grantee='sage_app' AND table_name='profiles' ORDER BY 1,2;"
```

Expect exactly `id/SELECT`, `profile_doc/SELECT`, `profile_doc/UPDATE`,
`profile_doc_updated_at/SELECT`, `profile_doc_updated_at/UPDATE`. Any table-level row is a
regression.

### 4. Confirm a fresh deploy picks it up

```bash
docker exec sage-verify psql -U postgres -c "CREATE DATABASE sage_fresh;"
docker exec sage-verify bash -c \
    "cd /schema && bash deploy_schema.sh 'postgresql://postgres:postgres@localhost/sage_fresh'"
```

`[OK] 15_profile_id_grant.sql` must appear in the output.

## Deploying to an existing database

The migration is a bare `GRANT` — idempotent, instant, no lock of consequence, no data change.

```bash
psql "$SAGE_SCHEMA_DSN" -f schema/15_profile_id_grant.sql
```

No server restart required; grants take effect on the next statement. **After applying, the
profile doc will begin populating on the next worker cycle that crosses
`PROFILE_UPDATE_THRESHOLD`** — it will not backfill retroactively, but nothing was lost, since
the source records were always written correctly.

## Rollback

```sql
REVOKE SELECT (id) ON profiles FROM sage_app, sage_migrator;
```

Returns to the current (broken) behaviour. There is no scenario where that is desirable, but it
is clean.

## Definition of done

- [ ] `GET /api/v1/profile/doc` returns 200 against a live database as `sage_app`
- [ ] Worker read path (`SELECT ... WHERE id = $1`) permitted
- [ ] Worker write path (`UPDATE ... WHERE id = $1`) permitted
- [ ] `api_key_hash`, `api_key_prefix` and `SELECT *` still denied
- [ ] Grant is column-scoped; no table-level SELECT on `profiles`
- [ ] `15_profile_id_grant.sql` runs in `deploy_schema.sh` on a fresh database
- [ ] Regression tests demonstrably fail without the fix

## Blocks

**PR #49** (`feat/context-layered-budget`) and **PR #51** (`feat/memory-inspect-page`) both read
the profile doc and fail without this fix — 4 and 2 integration failures respectively. **Merge
this first.** PRs #50, #52 and #53 are unaffected.
