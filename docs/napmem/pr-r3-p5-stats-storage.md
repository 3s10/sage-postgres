# Fix R3-P5: Complete profile_storage_bytes accounting

**Issue ID:** R3-P5  
**Branch:** `fix/stats-storage-complete`

## Fix

`profile_storage_bytes` now includes text + embedding estimate (384×4×count) + attachment bytes. Breakdown exposed in `profile_storage_breakdown`.

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_stats_endpoint.py -q
```

## Definition of done

- [ ] Breakdown fields present
- [ ] Total equals sum of breakdown
- [ ] `embedding_bytes` = embeddings × 1536
