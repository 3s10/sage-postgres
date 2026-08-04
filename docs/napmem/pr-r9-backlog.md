# R9 backlog — atomic rate limits, context assembly, doc refresh

**Branch:** `refactor/r9-backlog`

## Changes

1. **Atomic rate limits (R9-P2)** — `check_and_admit` is one locked operation (memory) or one SQL transaction (postgres INSERT … WHERE count < limit).
2. **Context assembly (R9-P2)** — budget primitives + `assemble_context_payload()` moved to `sage_context.py`; `memory_context` route is fetch + assemble.
3. **Doc refresh** — R8 adversarial review and fix plan updated to merged state; R9 plan added.

## Verify

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_rate_limit.py tests/test_context_budget.py -q
python -m pytest -q
```
