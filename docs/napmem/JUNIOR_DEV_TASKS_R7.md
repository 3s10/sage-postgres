# R7 Tasks — Junior Developer Checklist

> **Full guide:** [`JUNIOR_DEV_FULL_GUIDE_R7.md`](JUNIOR_DEV_FULL_GUIDE_R7.md)
> **Origin:** [`reviews/tencent_agent_memory_comparison.md`](../../reviews/tencent_agent_memory_comparison.md)

Merge **top to bottom**. Every PR is a draft — review before marking ready.

| # | PR | Branch | Issue | Type | Done |
|---|---|---|---|---|---|
| 1 | [#54](https://github.com/3s10/sage-postgres/pull/54) | `docs/tencent-memory-comparison` | — | docs | [ ] |
| 2 | [#57](https://github.com/3s10/sage-postgres/pull/57) | `fix/profile-id-column-grant` | R7-S1 | **P0 fix** | [ ] |
| 3 | [#49](https://github.com/3s10/sage-postgres/pull/49) | `feat/context-layered-budget` | R7-C1 | code | [ ] |
| 4 | [#50](https://github.com/3s10/sage-postgres/pull/50) | `feat/recall-telemetry` | R7-C2 | code | [ ] |
| 5 | [#51](https://github.com/3s10/sage-postgres/pull/51) | `feat/memory-inspect-page` | R7-C3 | code | [ ] |
| 6 | [#52](https://github.com/3s10/sage-postgres/pull/52) | `feat/skill-emit-experiment` | R7-C4 | **experiment** | [ ] |
| 7 | [#53](https://github.com/3s10/sage-postgres/pull/53) | `refactor/retrieval-module` | R7-C5 | refactor | [ ] |
| 8 | [#55](https://github.com/3s10/sage-postgres/pull/55) | `docs/context-assembly-spec` | — | docs | [ ] |
| 9 | [#56](https://github.com/3s10/sage-postgres/pull/56) | `docs/junior-dev-guide-r7` | — | docs | [ ] |

## Order matters in four places

1. **#54 first.** It explains why the others exist. Reading #49 without it, you cannot tell whether the budget default of 8000 was reasoned or arbitrary.
2. **#57 before #49 and #51.** Hard dependency, not a preference: both read the profile doc, and without #57's grant they show 4 and 2 integration failures respectively. #57 also fixes a P0 that is live on `main` right now — see below.
3. **#53 last of the code PRs.** #49 and #50 both edit the region #53 moves into a new file. #53 rebases onto whatever landed before it — doing it the other way means resolving the same conflict twice.
4. **#55 after all code.** It documents endpoints and log lines that do not exist until #49–#51 merge.

## #57 is a P0 that is live on `main`

`14_napmem_grants.sql` grants `sage_app` column-scoped access to `profile_doc` but **not to
`id`** — and PostgreSQL checks column privileges against every column a statement references,
including ones only in a `WHERE` clause. Every Phase 3 query filters by `id`, so all three
shipped paths fail with `permission denied for table profiles`:

- `GET /api/v1/profile/doc`
- the worker's profile-doc read (`sage_consolidate.py:512`)
- the worker's profile-doc write (`sage_consolidate.py:544`)

The profile doc is injected into **every agent system prompt**. It has never been readable or
writable by the application role, and the failure is silent: the client falls back to an empty
cache, the worker logs and continues.

**This was found by running PR #49's integration tests against a live database — not by
review.** That is the argument for the DB-backed run below, in one example.

## #52 is not like the others

It is an **experiment with explicit decision criteria**. Do not merge it because the tests pass — they do, and that is not the question. Run the dry run, read the generated files, and decide whether they are worth having. **Closing it is a valid, useful outcome.**

## Before every PR review

```powershell
git fetch origin
git checkout <branch>
$env:PYTHONPATH = "src"
python -m pytest tests -q
```

Expected totals per branch:

| Branch | Without a DB | **With a live DB** |
|---|---|---|
| `fix/profile-id-column-grant` | 118 passed, 32 skipped | **150 passed** |
| `feat/context-layered-budget` | 138 passed, 30 skipped | **168 passed** |
| `feat/recall-telemetry` | 139 passed, 25 skipped | **164 passed** |
| `feat/memory-inspect-page` | 143 passed, 28 skipped | **171 passed** |
| `feat/skill-emit-experiment` | 141 passed, 25 skipped | **166 passed** |
| `refactor/retrieval-module` | 140 passed, 25 skipped | **165 passed** |
| any docs branch | 118 passed, 25 skipped | 143 passed (baseline) |

> If you see `ERROR ... tmp_path`: your pytest basetemp directory does not exist.
> `mkdir .pytmp` then add `--basetemp=.pytmp`. Environment quirk, not a code failure.

## Verification status

**Every branch has been run against a live PostgreSQL** (`pgvector/pgvector:pg16`, schema
deployed through `deploy_schema.sh`). All integration tests pass; none are skipped. The
right-hand column above is measured, not predicted.

The DB-backed run is what found R7-S1. Two branches failed on it — #49 with 4 failures and #51
with 2 — and the cause was not their own code but a pre-existing schema defect that no
laptop-only run could surface. **That is the whole argument for doing this before merging.**

Set it up yourself in about a minute:

```bash
docker run -d --name sage-verify -e POSTGRES_PASSWORD=postgres \
    -e POSTGRES_DB=sage_test -p 55432:5432 pgvector/pgvector:pg16

docker cp schema sage-verify:/schema
# sed strips CRLF if you cloned on Windows — bash and psql both choke on it
docker exec sage-verify bash -c \
    "cd /schema && sed -i 's/\r$//' *.sh *.sql && bash deploy_schema.sh 'postgresql://postgres:postgres@localhost/sage_test'"

# schema roles are NOLOGIN by design; give the app role a password for testing
docker exec sage-verify psql -U postgres -d sage_test \
    -c "ALTER ROLE sage_app WITH LOGIN PASSWORD 'app';"

export SAGE_TEST_DSN="postgresql://sage_app:app@127.0.0.1:55432/sage_test"
export SAGE_SCHEMA_DSN="postgresql://postgres:postgres@127.0.0.1:55432/sage_test"
export SAGE_DSN="$SAGE_TEST_DSN" PYTHONPATH=src
python -m pytest tests -q
```

**`SAGE_TEST_DSN` must be the `sage_app` role, not the superuser.** Point it at `postgres` and
every grant-related test passes vacuously — which is exactly how R7-S1 stayed hidden.

### Still not verified

- **`gate_*` shell tests.** `gate_05_pgaudit_e2e` needs `shared_preload_libraries='pgaudit'`,
  `gate_03_pitr_restore` needs WAL archiving, `gate_09_tls_validate` needs the nginx TLS
  front end. None of that exists in a bare container. Run `tests/run_all_gates.py --require-live`
  on the deployment host before shipping.
- **The consolidation worker end to end.** No LLM endpoint was available, so
  `sage_consolidate` was not exercised against a real model.

## After all eight merge

Run Step 9 in [`RUNBOOK.md`](RUNBOOK.md) against the deployed host — one check per PR.

## PR template

```
## Issue
R7-CX — <title>

## What changed
- file: one-line why

## How I tested
<paste pytest output>
<paste the live-DB run, or state explicitly that you did not do one>

## Junior dev checklist
- [ ] verify steps from docs/napmem/pr-r7-*.md pass
- [ ] definition of done met
- [ ] DB-backed tests run against a real database, as sage_app (not superuser)
```
