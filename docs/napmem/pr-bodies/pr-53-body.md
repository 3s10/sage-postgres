## Summary

**R7-C5**: extracts the two retrieval arms and their fusion into `src/sage_retrieval.py`.

**This is a move, not a rewrite.** Function bodies are unchanged except for expanded docstrings. No behaviour, schema or API change.

## Problem (with example)

`src/sage_mcp_server.py` is ~1,530 lines and 137 symbols — models, auth, rate limiting, PII guards, retrieval and every route in one file.

Most of that is fine. A single-file FastAPI server is a legitimate shape and this one is well tested; splitting it wholesale would be churn.

**Retrieval is the exception, because it's the part that keeps changing.** Hybrid FTS, RRF fusion, the legacy-exclusion flag and transaction-local HNSW tuning all landed as edits to that one region, and it's where the next change lands too. That earns a boundary. The rest doesn't.

The concrete cost is in the tests. Importing `sage_mcp_server` runs its whole module-level config block — validating `SAGE_DSN`/`SAGE_ENV`/`SAGE_WORKERS` with `SystemExit` on invalid values, reconfiguring root logging, constructing the app. Hence the defensive line at the top of every retrieval test:

```python
os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")
```

A pure function that merges two ranked lists shouldn't need a database URL to be importable.

## What moved

`_similarity_score`, `_hybrid_enabled`, `_exclude_legacy`, `_fact_conditions`, `_tune_hnsw_ef_search`, `_vector_rows`, `_keyword_rows`, `_rrf_merge`, `_hybrid_pool_k`, `RRF_K` — each dropping its leading underscore, since they're now a module's public surface rather than one file's internals.

`_validate_search_embedding` **stayed** — it raises `HTTPException`, so it's an HTTP concern, and moving it would drag FastAPI into a module whose whole point is not needing the server.

## The allowlist moves with the code

`scripts/lint_tenant_boundary.py` permits raw `conn.fetch()` only inside `async with db_transaction(...)`. The retrieval arms receive `conn` as a parameter, so the lexical checker can't see the caller's transaction — they sit in `SAFE_DB_FUNCTIONS`, keyed by `file::function`. Moving and de-underscoring them invalidated all three keys and CI's `Tenant boundary lint` step failed with three "outside tenant transaction" findings.

**That's the lint working.** Each entry is a promise a human checked the call sites; a move that silently kept its exemption is the dangerous outcome. Keys re-pointed at `src/sage_retrieval.py::{vector_rows,keyword_rows,tune_hnsw_ef_search}`.

Worth knowing: the linter resolves paths relative to the working directory, so running it from anywhere but the repo root scans nothing and exits 0. Run it as CI does — `python3 scripts/lint_tenant_boundary.py` from the repo root.

## Two things worth a look in review

**The aliased import.** `sage_mcp_server` does `from sage_retrieval import rrf_merge as _rrf_merge, ...` rather than renaming ~20 call sites. Renaming would bury the actual change — a file move — under churn and make the diff unreviewable for "did anything change besides location?" `TestReExportIdentity` asserts each alias **is the same object** as its extracted function, so they can't silently diverge.

**`_search_hit` deleted, not moved.** Zero references anywhere in the repo (verified before deleting). It shaped a "legacy search-hit dict" no endpoint builds any more — both retrieval endpoints construct their results inline. Carrying dead code into a new module is how a new module becomes the old one.

## Files changed

| File | Change |
|---|---|
| `src/sage_retrieval.py` | **New** — arms, fusion, and the flags gating them |
| `src/sage_mcp_server.py` | Aliased imports; moved block and `_search_hit` deleted |
| `tests/test_retrieval_module.py` | **New** — 22 tests |
| `tests/test_hybrid_search.py` | One import line repointed |
| `docs/napmem/pr-r7-c5-retrieval-module.md` | **New** — plan, move table, rationale |

## Verification status

**Verified against a live PostgreSQL** (pgvector/pgvector:pg16, schema via `deploy_schema.sh`):

```
full suite, no DB:    140 passed, 25 skipped
full suite, live DB:  165 passed, 0 failed, 0 skipped
main baseline:        143 passed
```

This is the run that matters for a refactor: the integration tests that exercise hybrid retrieval end to end — `test_hybrid_finds_keyword_fact`, `test_vector_only_misses_keyword_fact`, `test_flag_off_response_shape_unchanged_plus_score` — all pass unchanged, which is direct evidence the extraction is behaviour-preserving rather than merely type-checking.

Independent of [#57](https://github.com/3s10/sage-postgres/pull/57) — verified passing both with and without that fix applied.

## How to verify (junior dev)

Prove it's a move, not a rewrite — the only *additions* to the server file should be the import block:

```bash
git diff main -- src/sage_mcp_server.py | grep '^+' | grep -v '^+++'
```

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests -q                              # 140 passed, 25 skipped
python -m pytest tests/test_retrieval_module.py -v     # 22 passed
```

`test_imports_without_any_env` spawns a fresh interpreter with every `SAGE_*` stripped and imports the module. Subprocess deliberately — import side effects happen once per process, so a monkeypatched env in a normal test body would prove nothing. **If it ever fails, someone added module-level config to `sage_retrieval` and undid the reason it exists.**

## Definition of done

- [ ] Imports in a fresh interpreter with no `SAGE_*` set
- [ ] Every alias is the same object as its extracted function
- [ ] Function bodies unchanged — diff is a move plus docstrings
- [ ] `_search_hit` confirmed unreferenced before deletion
- [ ] Flags still read per call, not captured at import
- [ ] Legacy exclusion still skipped when an explicit `fact_type` is given

## Risk / rollback

`git revert` is clean — nothing outside the new file and one import block changed. Caveat: the revert restores `_search_hit` as dead code.

## Merge order

**Merge this last.** #49 and #50 both edit the region this moves. Whichever lands first, this rebases onto it; the conflict is mechanical (moved block vs. import line), but the other order means resolving it twice.

After #49 lands, its four budget helpers are candidates to move here too — deliberately not done now, since a refactor depending on an unmerged branch isn't reviewable.

## Related docs

- [`docs/napmem/pr-r7-c5-retrieval-module.md`](docs/napmem/pr-r7-c5-retrieval-module.md)
- [`reviews/tencent_agent_memory_comparison.md`](reviews/tencent_agent_memory_comparison.md) (PR #54)
