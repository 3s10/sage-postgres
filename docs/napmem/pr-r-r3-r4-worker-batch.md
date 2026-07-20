# Fix R-R3 + R-R4: Worker batch deferral and Phase 3 counters

**Issue IDs:** R-R3, R-R4  
**Branch:** `fix/worker-batch-robustness`

## R-R3 — Reconcile LLM failure

**Problem:** On `LlmError`, reconcile defaulted to `store`, creating duplicates during outages.

**Fix:** Return `"deferred"`; do not advance checkpoint (mirror extraction deferral).

## R-R4 — Phase 3 counters

**Problem:** Counters incremented by `len(records)` including skipped reconciles.

**Fix:** Increment by `batch_written` (stored + updated + merged in this batch only).

## Verify

```bash
PYTHONPATH=src pytest tests/test_consolidate_unit.py::test_reconcile_returns_deferred_when_llm_fails -q
PYTHONPATH=src pytest tests/test_consolidate_unit.py -q
```
