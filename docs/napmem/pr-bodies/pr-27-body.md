## Summary

Fixes **R-R1**: `/memory/context` (prefetch path) now rejects invalid embeddings like `/memory/search`.

## Problem (with example)

`memory_search` rejected all-zero embeddings (cosine distance undefined). `memory_context` — called every turn by Hermes prefetch — only checked `embedding is not None`.

**Impact:** zero vectors could produce NaN scores or spurious hits on the hot path.

## Fix

Extract `_validate_search_embedding()` and call from both endpoints.

## Files changed

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | Shared validator + use in search + context |
| `tests/test_server_security.py` | `test_zero_embedding_rejected_on_context` |

## How to verify (junior dev)

```bash
git checkout fix/embedding-validation-parity
$env:PYTHONPATH = "src"
python -m pytest tests/test_server_security.py::test_zero_embedding_rejected_on_context -v
# Requires SAGE_TEST_DSN for live test
```

## Definition of done

- [ ] POST `/memory/context` with `[0.0]*384` → HTTP 400
- [ ] POST `/memory/search` behavior unchanged
- [ ] Error message mentions non-zero / finite

## Related docs

- [`docs/napmem/pr-r-r1-embedding-validation.md`](docs/napmem/pr-r-r1-embedding-validation.md)
