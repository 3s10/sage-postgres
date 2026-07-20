# Fix R3-R1: Malformed reconcile verdicts must skip, not store

**Issue ID:** R3-R1  
**Branch:** `fix/reconcile-malformed-skip`

## Problem

When the reconcile LLM returns `{"action": "update"}` without a valid `target_id`, or any unknown action, `reconcile_record` fell through to `_store_record` and created **duplicate facts**. That defeats Phase 2b deduplication and reintroduces retrieval noise.

## Fix

Treat malformed `update`, `merge`, and unknown actions like `skip-without-target`: log a warning and return `"skipped"` without writing.

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_consolidate_unit.py::test_reconcile_malformed_update_skips_not_stores -q
python -m pytest tests/test_consolidate_unit.py::test_reconcile_unknown_action_skips_not_stores -q
python -m pytest tests/test_consolidate_unit.py -q
```

## Definition of done

- [ ] `update` without resolvable `target_id` → `"skipped"`, zero `_store_record` calls
- [ ] Unknown action (e.g. `"destroy"`) → `"skipped"`, zero `_store_record` calls
- [ ] Valid `store` / fast-path still stores as before
- [ ] All `test_consolidate_unit.py` tests pass
