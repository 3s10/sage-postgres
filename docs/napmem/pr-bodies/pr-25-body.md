## Summary

Fixes **R-S4**: memory tool failures no longer leak internal exception text to the model.

## Problem (with example)

When `_request()` failed, `handle_tool_call` returned `{"error": str(exc)}`. Exception strings can contain paths, SQL fragments, or internal URLs — visible to the LLM and logs.

**Example attack surface:** `OSError("connection to postgresql://sage_app:secret@...")` returned verbatim.

## Fix

Return generic `{"error": "memory tool failed"}`. Full detail stays in `logger.debug` only.

## Files changed

| File | Change |
|---|---|
| `client/hermes/memory_provider/__init__.py` | Generic error in `handle_tool_call` except block |
| `tests/test_tools_and_profile.py` | Assert no exception text in response |

## How to verify (junior dev)

```bash
git checkout fix/sanitize-tool-errors
$env:PYTHONPATH = "src"
python -m pytest tests/test_tools_and_profile.py::test_tool_http_failure_returns_error_json -v
```

## Definition of done

- [ ] Tool HTTP failure returns `"memory tool failed"` only
- [ ] Response does not contain words from the underlying exception
- [ ] Test passes without live DB

## Related docs

- [`docs/napmem/pr-r-s4-tool-errors.md`](docs/napmem/pr-r-s4-tool-errors.md)
- Maps to **S-M3** in `SECURITY_REVIEW.md`
