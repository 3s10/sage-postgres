# Fix R-E1: Parse hybrid FTS query once per request

**Issue ID:** R-E1  
**Branch:** `fix/hybrid-fts-single-parse`

## Problem

`_keyword_rows` called `websearch_to_tsquery` twice (WHERE + ORDER BY).

## Fix

Use a CTE `q` so the tsquery is built once per request.

## Verify

```bash
PYTHONPATH=src pytest tests/test_hybrid_search.py -q
```
