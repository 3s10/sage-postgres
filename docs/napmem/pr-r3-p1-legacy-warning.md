# Fix R3-P1: WARNING when legacy turn-blob dual-write is on

**Issue ID:** R3-P1  
**Branch:** `fix/legacy-turn-facts-warning`

## Fix

One WARNING per session when `SAGE_LEGACY_TURN_FACTS=on` (default).

## Verify

```bash
python -m pytest tests/test_sync_turn.py::test_legacy_on_logs_warning_once -q
```

## Definition of done

- [ ] Default dual-write logs WARNING once
- [ ] `SAGE_LEGACY_TURN_FACTS=off` → no WARNING
- [ ] New session resets flag
