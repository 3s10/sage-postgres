# Fix R3-P2: Shrink worker advisory lock scope

**Issue ID:** R3-P2  
**Branch:** `fix/worker-advisory-lock-scope`

## Problem

Profile advisory lock was held for the entire cycle including slow LLM extraction.

## Fix

- Load checkpoint without lock
- `extract_records` outside lock
- Acquire lock only for reconcile+checkpoint per batch
- Separate short lock for upper-layer updates

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_consolidate_unit.py -q
```

## Definition of done

- [ ] No single lock spans LLM extraction
- [ ] Lock acquired/released per batch
- [ ] Unit tests pass
