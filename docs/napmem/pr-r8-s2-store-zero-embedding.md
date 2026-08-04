# Fix R8-S2: Reject zero/degenerate embeddings on store paths

**Issue ID:** R8-S2  
**Branch:** `fix/r8-s2-store-zero-embedding`

## Problem

`/memory/search` and `/memory/context` call `_validate_search_embedding()` which rejects
all-zero vectors (cosine distance undefined). `/memory/store` and `/memory/batch_store` did not,
allowing HNSW index pollution and skewed retrieval.

## Fix

Call `_validate_search_embedding(req.embedding)` in `memory_store` and inside the
`memory_batch_store` loop before `_resolve_store_embedding()`.

## Verify

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_store_embedding_guard.py -q
```

## Definition of done

- [ ] Zero vector store returns HTTP 400
- [ ] Batch store rejects zero vector in any item
- [ ] Search/store validation share one function
