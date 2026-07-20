# Fix R3-R2: Roll back reconcile batch on defer

**Issue ID:** R3-R2  
**Branch:** `fix/worker-batch-rollback`

## Problem

When reconcile returned `"deferred"` mid-batch, records stored **before** the defer were committed but the checkpoint did not advance. Retries could create duplicates or supersede churn.

## Fix

Raise `_BatchDeferred` inside the batch transaction so asyncpg rolls back **all** writes in that batch. Checkpoint update stays in the same transaction (only commits when the full batch succeeds).

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_consolidate_unit.py -q
```

## Definition of done

- [ ] Mid-batch `"deferred"` rolls back prior stores in that batch
- [ ] Checkpoint not advanced on deferred batch
- [ ] `_BatchDeferred` exists and is caught at batch boundary
- [ ] All consolidate unit tests pass
