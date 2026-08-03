## Summary

Fixes **R7-C1**: `/memory/context` assembles all four memory layers in one transaction and caps the response at a character budget.

Found while comparing SAGE against [`TencentCloud/TencentDB-Agent-Memory`](https://github.com/TencentCloud/TencentDB-Agent-Memory). Their retrieval contract is "L2/L3 bootstrap the context, L1/L0 are the fallback, all capped by item count and character budget." SAGE already builds all four layers — it just never assembled them into one response.

## Problem (with example)

**The endpoint was uncapped.** `AppendMessageRequest.content` allows 1 MiB and the handler tailed a hardcoded 20 messages, so the worst case is ~20 MB. The only budget in the system is `PREFETCH_TOTAL_BUDGET = 4000` inside the bundled Python client — every other caller, including the `curl` example in the runbook, gets the unbounded version.

**The upper pyramid was not in the path.** Getting the whole pyramid took three authenticated round trips (`/memory/context`, `/profile/doc`, `/topics`) in three separate transactions — so a profile doc and a topic set from different worker cycles could end up in one context block.

## Fix

Layers are assembled and budgeted highest-first:

```
profile (L3) → topics (L2) → facts (L1) → messages (L0)
```

Messages yield first because they are the only layer a caller can cheaply re-fetch (`GET /conversations/{id}/messages`). List layers drop **whole items** — half a fact reads as complete to the model but may have lost its qualifier. The profile doc is the one layer cut mid-value, since dropping it whole would discard the highest-value block.

New optional request fields, all defaulted, so **a pre-R7-C1 request body still validates**:

```jsonc
{ "budget_chars": 8000,           // 0 = uncapped
  "include_layers": ["profile", "topics", "facts", "messages"],
  "recent_messages": 20 }
```

New `budget` block on every response, so "did the agent actually get that fact?" is answerable from a log line:

```jsonc
"budget": { "limit_chars": 8000, "used_chars": 5312, "dropped": { "messages": 11 } }
```

Non-empty `dropped` also logs at WARNING — a bitten budget means the agent answered with less memory than exists.

Default is 8000 (≈2× the client budget) because the server cap is a **backstop, not a policy**: the client applies a similarity floor before budgeting and needs more candidates than it keeps.

## Files changed

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | `ContextRequest` model; `_item_chars` / `_fit_items` / `_fit_text` / `_budget_report`; four-layer `memory_context` |
| `client/hermes/memory_provider/__init__.py` | `prefetch()` declares the layers it formats |
| `tests/test_context_budget.py` | **New** — 20 pure unit tests, 5 integration |
| `docs/napmem/pr-r7-c1-context-budget.md` | **New** — full plan, rationale, verification |

Nothing removed. `/profile/doc`, `/topics` and `/topics/{id}` are unchanged — the Hermes client keeps using the dedicated profile endpoint on purpose, because it TTL-caches for 600s and the worker only rewrites the doc every ~50 records.

## Verification status

**Verified against a live PostgreSQL** (pgvector/pgvector:pg16, schema deployed via `deploy_schema.sh`):

```
full suite, live DB:  168 passed, 0 failed, 0 skipped
main baseline:        143 passed
```

All 5 integration tests in `test_context_budget.py` genuinely ran — no longer skipped.

> **Requires [#57](https://github.com/3s10/sage-postgres/pull/57).** Without it this branch shows **4 integration failures**: the new `profile` layer reads `profiles`, which trips a pre-existing incomplete column grant (`GET /api/v1/profile/doc` is broken on `main` for the same reason). #57 is a one-line schema fix. **Merge it first.**

## How to verify (junior dev)

```powershell
git checkout feat/context-layered-budget
$env:PYTHONPATH = "src"
python -m pytest tests/test_context_budget.py -v   # 20 passed, 5 skipped (no DB)
python -m pytest tests -q                          # 138 passed, 30 skipped
```

With a live database (after #57):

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
python -m pytest tests -q                          # 168 passed
```

Prove the cap by hand:

```bash
curl -sS -X POST http://127.0.0.1:8744/api/v1/memory/context \
  -H "Authorization: Bearer $SAGE_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"embedding\": $(python -c 'print([0.1]*384)'), \"budget_chars\": 200}" | python -m json.tool
# used_chars must be <= 200; dropped counts what was withheld
```

## Definition of done

- [ ] All four layers returned in one transaction
- [ ] `used_chars <= limit_chars` for every non-zero budget
- [ ] `budget_chars: 0` is uncapped and reports `limit_chars: 0`
- [ ] Unrequested layers absent; budgeted-away items counted in `budget.dropped`
- [ ] Unknown layer name → 422, not a silently short response
- [ ] Messages still chronological after budgeting
- [ ] WARNING logged when anything is dropped
- [ ] Pre-R7-C1 request bodies still work

## Risk / rollback

Single commit, no schema change, no migration. `git revert` restores the prior endpoint exactly; callers using the new fields would silently fall back to the old shape, since the old handler ignored unknown body fields.

## Merge order

**After [#57](https://github.com/3s10/sage-postgres/pull/57)** (hard dependency — 4 integration failures without it), and **before [#53](https://github.com/3s10/sage-postgres/pull/53)**, which moves these helpers into `src/sage_retrieval.py` and will rebase on top.

## Related docs

- [`docs/napmem/pr-r7-c1-context-budget.md`](docs/napmem/pr-r7-c1-context-budget.md)
- [`reviews/tencent_agent_memory_comparison.md`](reviews/tencent_agent_memory_comparison.md) (PR #54)
