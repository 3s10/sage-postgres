## Summary

Adds **R7-C2**: a per-retrieval recall signal in production, plus a stdlib-only aggregator to trend it.

From the [`TencentDB-Agent-Memory`](https://github.com/TencentCloud/TencentDB-Agent-Memory) comparison — they run `metric-tracking-recall.ts` continuously. The signal is worth copying; their five metric backends are not.

## Problem (with example)

SAGE measures retrieval quality **on demand, against a frozen set** (`scripts/eval_retrieval.py` → `docs/napmem/*.json`). That proved Phase 1's +50% hit@5 and it's the right tool for "did this change help?"

It can't answer "is quality drifting *right now*?" These all fail silently today:

- HNSW index degrading as the corpus outgrows the tuned `ef_search`
- a client that starts sending unnormalized embeddings
- a corpus that outgrows `top_k=5` — the answer exists but never makes the cut
- `SAGE_HYBRID_SEARCH` flipped off during an incident and never flipped back

From outside they look identical: the agent just starts answering as if it forgot things. Detection today is "a human notices".

## Fix

One flat line per retrieval, emitted **after the response is final**:

```
recall endpoint=context hybrid=1 returned=5 usable=4 top=0.7912 median=0.5140 empty=0
```

**WARNING when `empty=1`, INFO otherwise** — that's the whole alerting story. Watch only WARNING and you catch every turn where the agent had no memory.

Three decisions worth a look in review:

- **Keyword-only hits count as `usable` but not as scores.** FTS hits arrive with no score (same shape the Hermes client already treats as "keep"). Scoring them `0.0` would drag the percentiles down and manufacture a phantom regression every time hybrid search worked *well*.
- **`na` ≠ `0.0`.** `na` = no hit carried a score; `0.0` = a real, terrible score. Collapsing them makes "hybrid found two exact matches" look like "the vector index returned garbage".
- **Endpoint and arm are never pooled.** `/memory/context` fires every agent turn, `/memory/search` only when the model asks. Averaged, a search-recall collapse hides behind prefetch volume.

`scripts/report_recall.py` reads journald/`docker logs`/files and prints the trend:

```
group             queries   empty  usable     p50     p90
------------------------------------------------------------
context/hybrid         42    7.1%    3.40   0.612   0.804
search/vector           6    0.0%    4.00   0.559   0.702
```

## Files changed

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | `SAGE_RECALL_FLOOR`; pure `_recall_signal()`; `_log_recall()`; both retrieval endpoints |
| `scripts/report_recall.py` | **New** — stdlib only, `--json`, `--fail-over-empty-rate` for cron |
| `tests/test_recall_telemetry.py` | **New** — 21 pure tests, incl. emitter↔parser round trip |
| `docs/napmem/pr-r7-c2-recall-telemetry.md` | **New** — plan, rationale, verification, tuning |

**No behaviour change to retrieval.** Telemetry is computed from the already-assembled response list. If any of it alters what a caller receives, that's a bug.

## Why log lines, not a metrics table

High-volume, low-value-per-row. An INSERT per retrieval on the hot path buys SQL queryability that a stdlib script already provides by parsing the stream.

**Named ceiling:** log retention. If you need more history than journald keeps, promote the emitter to a table with a policy in `schema/08_retention.sql` — the emitter is one function and the parser is already separate.

## Verification status

**Verified against a live PostgreSQL** (pgvector/pgvector:pg16, schema via `deploy_schema.sh`):

```
full suite, no DB:    139 passed, 25 skipped
full suite, live DB:  164 passed, 0 failed, 0 skipped
main baseline:        143 passed
```

The emitter now runs against real retrievals through the API, so the round-trip test pins a format that was actually produced end to end rather than one constructed in a fixture.

Independent of [#57](https://github.com/3s10/sage-postgres/pull/57) — verified passing both with and without that fix applied.

## How to verify (junior dev)

```powershell
git checkout feat/recall-telemetry
$env:PYTHONPATH = "src"
python -m pytest tests/test_recall_telemetry.py -v   # 21 passed, no DB needed
python -m pytest tests -q                            # 139 passed, 25 skipped
```

The test file contains sample lines in the emitted format, so it doubles as a parser fixture:

```bash
python scripts/report_recall.py --json tests/test_recall_telemetry.py
journalctl -u sage --since "1 hour ago" | python scripts/report_recall.py
```

Confirm it's observational — the two response bodies must be byte-identical:

```bash
SAGE_LOG_LEVEL=WARNING curl -sS ... > a.json
SAGE_LOG_LEVEL=INFO    curl -sS ... > b.json
diff a.json b.json
```

## Definition of done

- [ ] Every retrieval emits one `recall ` line; empty → WARNING, else INFO
- [ ] Keyword-only hits count toward `usable`, not toward `top`/`median`
- [ ] `na` and `0.0` distinguishable in both emitter and parser
- [ ] Response bodies unchanged with telemetry on or off
- [ ] Aggregator groups by endpoint **and** arm, never pooled
- [ ] `--fail-over-empty-rate` exits 2 on breach
- [ ] Emitter↔parser round trip asserted in CI

## Risk / rollback

Single commit, no schema change, no migration, no new dependency. `git revert` removes the log lines and leaves `report_recall.py` dead but harmless.

## Merge order

Independent — touches different lines of `memory_search` / `memory_context` than #49, but both edit the tail of those two functions, so **whichever merges second needs a trivial rebase**.

## Related docs

- [`docs/napmem/pr-r7-c2-recall-telemetry.md`](docs/napmem/pr-r7-c2-recall-telemetry.md)
- [`reviews/tencent_agent_memory_comparison.md`](reviews/tencent_agent_memory_comparison.md) (PR #54)
