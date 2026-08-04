# R9: Embedding boundaries, attachment scan extract, XFF hardening

**Branch:** `refactor/r9-embedding-boundaries`

## P0 — Security boundaries

- `src/sage_embeddings.py` — null-safe validation, magnitude² zero check, overflow guard on `v*v`, `math.isfinite(sim)` on store verify
- `_client_ip` — rightmost XFF hop from trusted proxy (anti-spoof with nginx `$proxy_add_x_forwarded_for`)

## P1 — Module extraction

- `src/sage_attachments.py` — `scan_attachment` (+ `bytearray`/`memoryview`)
- `src/sage_context.py` — `fetch_context_layers()` for `/memory/context` DB reads

## Verify

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_sage_embeddings.py tests/test_store_embedding_guard.py tests/test_client_ip.py tests/test_guard.py -q
python -m pytest -q
```

## Ops note

Canonical nginx uses `$proxy_add_x_forwarded_for`; SAGE now reads the **rightmost** hop when the peer is in `SAGE_TRUSTED_PROXY_IPS`.
