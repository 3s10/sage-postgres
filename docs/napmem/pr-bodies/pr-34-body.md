## Summary

Fixes **R3-R2**: mid-batch reconcile defer now rolls back the entire batch transaction.

## What changed

| File | Change |
|---|---|
| `src/sage_consolidate.py` | `_BatchDeferred` exception; raise on defer to rollback batch |
| `tests/test_consolidate_unit.py` | `test_batch_deferred_is_rollback_signal` |

## Definition of done

- [ ] Deferred mid-batch → no partial commits
- [ ] Checkpoint unchanged on defer
- [ ] Unit tests pass

## Related docs

- [`docs/napmem/pr-r3-r2-worker-batch-rollback.md`](docs/napmem/pr-r3-r2-worker-batch-rollback.md)
