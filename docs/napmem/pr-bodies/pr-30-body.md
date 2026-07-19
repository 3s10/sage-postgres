## Summary

Fixes **R-E1**: hybrid keyword search parses the FTS query once per request.

## Problem (with example)

`_keyword_rows` called `websearch_to_tsquery('english', $1)` in both WHERE and ORDER BY — duplicate parse work every hybrid search.

**Impact:** minor at current scale (~58 ms p50); matters at high QPS.

## Fix

Use a CTE `q AS (SELECT websearch_to_tsquery(...) AS tsq)` and reference `q.tsq` in filter and rank.

## Files changed

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | `_keyword_rows` SQL rewrite |

## How to verify (junior dev)

```bash
git checkout fix/hybrid-fts-single-parse
$env:PYTHONPATH = "src"
python -m pytest tests/test_hybrid_search.py -v
# Requires SAGE_TEST_DSN + schema 09_fts
```

## Definition of done

- [ ] Hybrid search tests pass
- [ ] SQL uses single CTE for tsquery
- [ ] No behavior change in result ranking

## Related docs

- [`docs/napmem/pr-r-e1-hybrid-fts.md`](docs/napmem/pr-r-e1-hybrid-fts.md)
