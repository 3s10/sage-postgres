# Fix R-S3: Scope stats storage to tenant profile

**Issue ID:** R-S3  
**Branch:** `fix/stats-profile-storage`

## Problem

`GET /api/v1/stats` returned `database_size_total` from `pg_database_size()`,
which leaks whole-database size to any authenticated profile (multi-tenant recon).

## Fix

Replace with `profile_storage_bytes`: sum of `octet_length(text)` on this
profile's facts plus `octet_length(content)` on its messages.

## Verify

```bash
PYTHONPATH=src pytest tests/test_stats_endpoint.py -q
# Requires SAGE_TEST_DSN for live test
```

## Definition of done

- [ ] Response has `profile_storage_bytes` (integer), not `database_size_total`
- [ ] Seeding a fact increases the byte count for that profile only
- [ ] `test_stats_shape_and_consistency` asserts `profile_storage_bytes >= len(seed text)`

## Files changed

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | Replace `pg_database_size()` with per-profile byte sum |
| `tests/test_stats_endpoint.py` | Expect `profile_storage_bytes`; assert minimum after seed |
