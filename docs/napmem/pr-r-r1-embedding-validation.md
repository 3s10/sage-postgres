# Fix R-R1: Embedding validation on /memory/context

**Issue ID:** R-R1  
**Branch:** `fix/embedding-validation-parity`

## Problem

`/memory/search` rejected all-zero embeddings; `/memory/context` (prefetch path) did not.

## Fix

Extract `_validate_search_embedding()` and call from both endpoints.

## Verify

```bash
PYTHONPATH=src pytest tests/test_server_security.py::test_zero_embedding_rejected_on_context -q
```
