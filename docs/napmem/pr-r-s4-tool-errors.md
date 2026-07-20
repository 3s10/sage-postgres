# Fix R-S4: Sanitize memory tool error responses

**Issue ID:** R-S4  
**Branch:** `fix/sanitize-tool-errors`

## Problem

`handle_tool_call` returned `str(exc)` to the model, leaking paths, SQL, or URLs.

## Fix

Return generic `{"error": "memory tool failed"}`; keep detail in DEBUG logs only.

## Verify

```bash
PYTHONPATH=src pytest tests/test_tools_and_profile.py::test_tool_http_failure_returns_error_json -q
```
