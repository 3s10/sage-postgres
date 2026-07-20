# Fix R3-P4: Chunk batch_store transactions

**Issue ID:** R3-P4  
**Branch:** `fix/batch-store-chunking`

## Fix

`BATCH_STORE_CHUNK=20` — at most 20 facts per DB transaction.

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_batch_store_chunking.py -q
```

## Definition of done

- [ ] 25-fact batch opens 2 transactions
- [ ] All facts still returned in response
