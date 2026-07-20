## Summary

Fixes **R3-S2**: optional server verify/re-embed on `/memory/store` and `/memory/batch_store`.

## Env flags

- `SAGE_VERIFY_STORE_EMBEDDINGS=on` — reject mismatched client vectors
- `SAGE_REEMBED_ON_STORE=on` — server embeds text (ignores client vector)

## Definition of done

- [ ] `tests/test_store_embedding_guard.py` passes

## Related docs

- [`docs/napmem/pr-r3-s2-store-embedding-guard.md`](docs/napmem/pr-r3-s2-store-embedding-guard.md)
