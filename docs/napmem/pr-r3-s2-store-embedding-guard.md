# Fix R3-S2: Optional server-side store embedding guard

**Issue ID:** R3-S2  
**Branch:** `fix/store-embedding-guard`

## Problem

Server accepted arbitrary client embeddings, allowing ranking manipulation.

## Fix

Opt-in flags (default off for backward compatibility):

| Env | Behavior |
|---|---|
| `SAGE_VERIFY_STORE_EMBEDDINGS=on` | Reject store when client vector cosine similarity to server MiniLM embed is below 0.85 |
| `SAGE_REEMBED_ON_STORE=on` | Ignore client vector; server embeds text (strongest fix) |

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_store_embedding_guard.py -q
```

## Definition of done

- [ ] Default path unchanged (client embedding stored)
- [ ] Verify mode rejects mismatched vectors with 400
- [ ] Re-embed mode stores server vector
- [ ] Unit tests pass without loading MiniLM (mocked embedder)
