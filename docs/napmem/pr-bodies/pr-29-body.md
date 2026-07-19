## Summary

Fixes **R-R3** and **R-R4** in the consolidation worker batch loop.

## R-R3 — Reconcile LLM failure (with example)

**Before:** On `LlmError`, reconcile defaulted to `store` → duplicate facts during LLM outages.

**After:** Return `"deferred"`; break batch loop **without advancing checkpoint** (same policy as extraction deferral).

## R-R4 — Phase 3 counters (with example)

**Before:** `records_since_topic_update += len(records)` even when reconcile returned `"skipped"`.

**After:** Increment by `batch_written` (stored + updated + merged in **this batch only**).

## Files changed

| File | Change |
|---|---|
| `src/sage_consolidate.py` | Defer action; per-batch written count |
| `tests/test_consolidate_unit.py` | `test_reconcile_returns_deferred_when_llm_fails` |

## How to verify (junior dev)

```bash
git checkout fix/worker-batch-robustness
$env:PYTHONPATH = "src"
python -m pytest tests/test_consolidate_unit.py -v
```

No live DB required for unit tests.

## Definition of done

- [ ] Reconcile LLM failure → `"deferred"`, no new fact row
- [ ] Checkpoint not advanced on deferred batch
- [ ] Phase 3 counters increment only on written records
- [ ] All consolidate unit tests pass

## Related docs

- [`docs/napmem/pr-r-r3-r4-worker-batch.md`](docs/napmem/pr-r-r3-r4-worker-batch.md)
