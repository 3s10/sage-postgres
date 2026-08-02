# R7 Tasks — Junior Developer Checklist

> **Full guide:** [`JUNIOR_DEV_FULL_GUIDE_R7.md`](JUNIOR_DEV_FULL_GUIDE_R7.md)
> **Origin:** [`reviews/tencent_agent_memory_comparison.md`](../../reviews/tencent_agent_memory_comparison.md)

Merge **top to bottom**. Every PR is a draft — review before marking ready.

| # | PR | Branch | Issue | Type | Done |
|---|---|---|---|---|---|
| 1 | [#54](https://github.com/3s10/sage-postgres/pull/54) | `docs/tencent-memory-comparison` | — | docs | [ ] |
| 2 | [#49](https://github.com/3s10/sage-postgres/pull/49) | `feat/context-layered-budget` | R7-C1 | code | [ ] |
| 3 | [#50](https://github.com/3s10/sage-postgres/pull/50) | `feat/recall-telemetry` | R7-C2 | code | [ ] |
| 4 | [#51](https://github.com/3s10/sage-postgres/pull/51) | `feat/memory-inspect-page` | R7-C3 | code | [ ] |
| 5 | [#52](https://github.com/3s10/sage-postgres/pull/52) | `feat/skill-emit-experiment` | R7-C4 | **experiment** | [ ] |
| 6 | [#53](https://github.com/3s10/sage-postgres/pull/53) | `refactor/retrieval-module` | R7-C5 | refactor | [ ] |
| 7 | [#55](https://github.com/3s10/sage-postgres/pull/55) | `docs/context-assembly-spec` | — | docs | [ ] |
| 8 | [#56](https://github.com/3s10/sage-postgres/pull/56) | `docs/junior-dev-guide-r7` | — | docs | [ ] |

## Order matters in three places

1. **#54 first.** It explains why the other seven exist. Reading #49 without it, you cannot tell whether the budget default of 8000 was reasoned or arbitrary.
2. **#53 last of the code PRs.** #49 and #50 both edit the region #53 moves into a new file. #53 rebases onto whatever landed before it — doing it the other way means resolving the same conflict twice.
3. **#55 after all code.** It documents endpoints and log lines that do not exist until #49–#51 merge.

## #52 is not like the others

It is an **experiment with explicit decision criteria**. Do not merge it because the tests pass — they do, and that is not the question. Run the dry run, read the generated files, and decide whether they are worth having. **Closing it is a valid, useful outcome.**

## Before every PR review

```powershell
git fetch origin
git checkout <branch>
$env:PYTHONPATH = "src"
python -m pytest tests -q
```

Expected totals per branch (all without a database):

| Branch | Expected |
|---|---|
| `feat/context-layered-budget` | 138 passed, 30 skipped |
| `feat/recall-telemetry` | 139 passed, 25 skipped |
| `feat/memory-inspect-page` | 143 passed, 28 skipped |
| `feat/skill-emit-experiment` | 141 passed, 25 skipped |
| `refactor/retrieval-module` | 140 passed, 25 skipped |
| any docs branch | 118 passed, 25 skipped (unchanged baseline) |

> If you see `ERROR ... tmp_path`: your pytest basetemp directory does not exist.
> `mkdir .pytmp` then add `--basetemp=.pytmp`. Environment quirk, not a code failure.

## What was NOT verified, and why

**No PR in this set has had its DB-backed tests run.** Every branch was developed without a live PostgreSQL, so:

- all `gate_*` tests are **unverified**
- every integration test in the new files is **skipped, not passing**

The pure unit tests are the ones that ran. Before merging any code PR, run the full suite against a real database:

```bash
export SAGE_TEST_DSN="postgresql://sage_app:app@localhost/sage_test"
export SAGE_SCHEMA_DSN="postgresql://postgres:postgres@localhost/sage_test"
export PYTHONPATH=src
python -m pytest tests -q
python tests/run_all_gates.py
```

**Treat "138 passed" on your laptop as "the arithmetic is right", not "this works."**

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
- [ ] verify steps from docs/napmem/pr-r7-cX-*.md pass
- [ ] definition of done met
- [ ] DB-backed tests run against a real database
```
