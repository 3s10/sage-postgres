# Fix R3-R3: Episodic sync failures visible in logs

**Issue ID:** R3-R3  
**Branch:** `fix/episodic-sync-warnings`

## Problem

Episodic `sync_turn` failures logged at DEBUG only. Operators could miss L1 (episodic layer) outages while prefetch still worked.

## Fix

Mirror prefetch (R-R5): one WARNING per session on conversation ensure or message append failure.

## Verify

```bash
python -m pytest tests/test_sync_turn.py::test_episodic_failure_logs_warning_once -q
python -m pytest tests/test_sync_turn.py -q
```

## Definition of done

- [ ] First episodic failure → one WARNING
- [ ] Second failure same session → no additional WARNING
- [ ] New session (`initialize`) resets the flag
- [ ] All `test_sync_turn.py` tests pass
