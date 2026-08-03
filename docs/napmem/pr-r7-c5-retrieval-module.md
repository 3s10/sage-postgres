# Refactor R7-C5: extract `src/sage_retrieval.py`

**Issue ID:** R7-C5
**Priority:** P3
**Branch:** `refactor/retrieval-module`
**Origin:** comparative review against `TencentCloud/TencentDB-Agent-Memory` (see `reviews/tencent_agent_memory_comparison.md`)

## Problem

`src/sage_mcp_server.py` is ~1,530 lines and 137 symbols: request models, authentication, rate
limiting, PII guards, retrieval and every route in one file.

Most of that is fine. A single-file FastAPI server is a legitimate shape and this one is well
tested — splitting it wholesale would be churn for its own sake.

**Retrieval is the exception, because it is the part that keeps changing.** Hybrid FTS, RRF
fusion, the legacy-exclusion flag and transaction-local HNSW tuning all landed as edits to that
one region. It is where the next change lands too. That earns a boundary; the rest does not.

The concrete cost today is in the tests. Importing `sage_mcp_server` runs its entire
module-level configuration block — validating `SAGE_DSN`, `SAGE_ENV` and `SAGE_WORKERS` with
`SystemExit` on any invalid value, reconfiguring root logging, and constructing the FastAPI app.
That is why pure fusion tests open with a defensive:

```python
os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")
```

A pure function that merges two ranked lists should not need a database URL to be importable.

## What this PR changes

| File | Change |
|---|---|
| `src/sage_retrieval.py` | **New** — the two arms, their fusion, and the flags that gate them |
| `src/sage_mcp_server.py` | Imports from `sage_retrieval`, aliased to the original private names |
| `src/sage_mcp_server.py` | **Deletes** `_search_hit` — dead code, see below |
| `scripts/lint_tenant_boundary.py` | Re-point `SAFE_DB_FUNCTIONS` at the new module paths |
| `tests/test_retrieval_module.py` | **New** — 22 tests incl. a subprocess env-free import check |
| `tests/test_hybrid_search.py` | `TestRrfMerge` now imports from `sage_retrieval` |

### The tenant-boundary allowlist has to move with the code

`scripts/lint_tenant_boundary.py` permits raw `conn.fetch()` / `conn.execute()` only inside an
`async with db_transaction(...)` block. The retrieval arms take a `conn` as a parameter, so the
lexical checker cannot see the caller's transaction — they are listed in `SAFE_DB_FUNCTIONS`,
which is keyed by `file::function`:

```python
"src/sage_mcp_server.py::_vector_rows"   →   "src/sage_retrieval.py::vector_rows"
"src/sage_mcp_server.py::_keyword_rows"  →   "src/sage_retrieval.py::keyword_rows"
"src/sage_mcp_server.py::_tune_hnsw_ef_search" → "src/sage_retrieval.py::tune_hnsw_ef_search"
```

Moving and de-underscoring those functions invalidated all three keys, so CI's
`Tenant boundary lint` step failed with three "outside tenant transaction" findings.

**This is the lint behaving correctly.** Each allowlist entry is a promise that a human checked
the call sites; a move that silently kept its exemption would be the dangerous outcome. The
failure mode to note is that the linter resolves paths relative to the working directory — run
it from anywhere but the repo root and it scans nothing and exits 0. Always run it as
`python3 scripts/lint_tenant_boundary.py` from the repo root, exactly as CI does.

**This is a move, not a rewrite.** Function bodies are unchanged except for expanded docstrings.
No behaviour change, no schema change, no API change.

### What moved

| Old name (`sage_mcp_server`) | New name (`sage_retrieval`) |
|---|---|
| `_similarity_score` | `similarity_score` |
| `_hybrid_enabled` | `hybrid_enabled` |
| `_exclude_legacy` | `exclude_legacy` |
| `_fact_conditions` | `fact_conditions` |
| `_tune_hnsw_ef_search` | `tune_hnsw_ef_search` |
| `_vector_rows` | `vector_rows` |
| `_keyword_rows` | `keyword_rows` |
| `_rrf_merge` | `rrf_merge` |
| `_hybrid_pool_k` | `hybrid_pool_k` |
| `RRF_K` | `RRF_K` |

Names lose the leading underscore because they are now a module's public surface rather than
one file's internals.

### What stayed

`_validate_search_embedding` remains in `sage_mcp_server`. It raises `HTTPException`, which
makes it an HTTP-layer concern — moving it would drag FastAPI into a module whose whole point is
that it does not need the server.

### Why the aliased import instead of renaming call sites

```python
from sage_retrieval import (
    rrf_merge as _rrf_merge,
    vector_rows as _vector_rows,
    ...
)
```

Renaming ~20 call sites would bury the actual change — a file move — under unrelated churn, and
make the diff impossible to review for "did anything change besides the location?" The aliases
are internal to `sage_mcp_server` and cost one import block. New code should import from
`sage_retrieval` directly.

`TestReExportIdentity` asserts each alias **is the same object** as the extracted function, so
the two cannot silently diverge.

### Dead code removed

`_search_hit` had zero references anywhere in the repo — confirmed with a reference check before
deletion. It shaped a `facts` row into a "legacy search-hit dict" that no endpoint builds any
more; both `/memory/search` and `/memory/context` construct their result dicts inline. Deleted
rather than moved: carrying dead code into a new module is how a new module becomes the old one.

## How to verify (junior dev)

### 1. Prove it is a move, not a rewrite

```bash
git checkout refactor/retrieval-module
git diff main -- src/sage_mcp_server.py | grep '^+' | grep -v '^+++'
```

The only additions to the server file should be the import block. Everything else in that file's
diff is deletion.

### 2. Full suite

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests -q
```

Expect **140 passed, 25 skipped** (118 baseline + 22 new). No test was changed except the one
import line in `test_hybrid_search.py`.

### 3. The point of the refactor

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_retrieval_module.py -v
```

`test_imports_without_any_env` spawns a fresh interpreter with every `SAGE_*` variable stripped
and imports the module. It runs as a subprocess deliberately — import side effects happen once
per process, so by the time a normal test body runs, a monkeypatched environment would prove
nothing.

**If that test ever fails, someone added module-level configuration to `sage_retrieval` and undid
the reason it exists.**

### 4. By hand

```bash
# From a plain REPL, no env, no server:
PYTHONPATH=src python -c "
import sage_retrieval as r
print(r.hybrid_pool_k(5))        # 20
print(r.similarity_score(0.4))   # 0.6
print(r.rrf_merge([{'id':'a','distance':0.1}], [{'id':'a'}], 5))
"
```

### 5. Confirm `_search_hit` really was dead before trusting the deletion

```bash
git checkout main
grep -rn "_search_hit" --include=*.py .   # only the definition itself
```

## Rollback

`git revert`. The aliased imports mean nothing outside `sage_retrieval.py` and one import block
changed, so the revert is clean. The one caveat is `_search_hit`, which the revert restores as
dead code again.

## Definition of done

- [ ] `sage_retrieval` imports in a fresh interpreter with no `SAGE_*` set
- [ ] Every alias in `sage_mcp_server` is the same object as its extracted function
- [ ] Function bodies unchanged — the diff is a move plus docstrings
- [ ] `_search_hit` confirmed unreferenced before deletion
- [ ] Flags still read per call, not captured at import
- [ ] Legacy exclusion still skipped when an explicit `fact_type` is supplied
- [ ] 140 passed, 25 skipped

## Merge order

**Merge this last.** PRs #49 (`feat/context-layered-budget`) and #50 (`feat/recall-telemetry`)
both edit the region this PR moves. Whichever merges first, this branch rebases onto it — the
conflict is mechanical (the moved block versus the import line), but doing it in the other order
means resolving the same conflict twice.

After #49 lands, its four budget helpers (`_item_chars`, `_fit_items`, `_fit_text`,
`_budget_report`) are candidates to move here too. Deliberately **not** done in this PR: they do
not exist on `main` yet, and a refactor that depends on an unmerged branch is not reviewable.
