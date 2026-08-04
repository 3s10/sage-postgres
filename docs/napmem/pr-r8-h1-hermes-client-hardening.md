# Fix R8-H1: Hermes MemoryProvider client hardening

**Issue ID:** R8-H1  
**Branch:** `fix/r8-h1-hermes-client-hardening`

## Problem

1. `~/.hermes/sage.env` permissions were documented as mode 600 but never enforced.
2. Profile doc injected in `prefetch()` lacked the untrusted-data banner that facts already had.

## Fix

1. `_check_env_file_permissions()` — called from `_load_env()`; raises if mode includes group/other read.
2. Shared `_UNTRUSTED_PROFILE_BANNER` constant used for profile doc and fact blocks.

## Verify

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_hermes_client_hardening.py tests/test_prefetch_budget.py -q
```

## Definition of done

- [ ] World-readable `sage.env` fails at provider init
- [ ] Profile doc prefetch includes untrusted banner
- [ ] Existing prefetch budget tests still pass
