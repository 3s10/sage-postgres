## Summary

Fixes **R-R5**: prefetch failures are visible in operator logs.

## Problem (with example)

When SAGE was down, `prefetch()` returned `""` with only DEBUG logging. Operators could not distinguish "no memories" from "SAGE unavailable" — agents ran blind with no warning.

## Fix

- Log **once per session** at WARNING when prefetch fails
- Reset flag when `initialize()` gets a new `session_id`

Agent behavior unchanged (still returns empty string — must not kill the turn).

## Files changed

| File | Change |
|---|---|
| `client/hermes/memory_provider/__init__.py` | `_prefetch_failure_logged` flag + WARNING |
| `tests/test_tools_and_profile.py` | Assert WARNING in caplog |

## How to verify (junior dev)

```bash
git checkout fix/client-prefetch-warnings
$env:PYTHONPATH = "src"
python -m pytest tests/test_tools_and_profile.py::test_profile_doc_failure_degrades_silently -v
```

## Definition of done

- [ ] First prefetch failure logs WARNING
- [ ] Second failure in same session does not spam logs
- [ ] New session resets warning flag
- [ ] Agent still gets empty prefetch (no crash)

## Related docs

- [`docs/napmem/pr-r-r5-prefetch-warnings.md`](docs/napmem/pr-r-r5-prefetch-warnings.md)
