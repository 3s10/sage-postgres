## Summary

Fixes **R-S3**: removes whole-database size leak from `GET /api/v1/stats`.

## Problem (with example)

Any authenticated profile could call `/api/v1/stats` and receive `database_size_total` from `pg_database_size()` — the **entire database** size, not their tenant data.

**Before:** multi-tenant recon — one API key learns operator scaling signals.

## Fix

Replace `database_size_total` with **`profile_storage_bytes`**: sum of `octet_length(text)` on this profile's facts plus `octet_length(content)` on its messages.

## Files changed

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | Tenant-scoped byte sum in `get_stats()` |
| `tests/test_stats_endpoint.py` | Expect `profile_storage_bytes`; assert minimum after seed |

## How to verify (junior dev)

```bash
git checkout fix/stats-profile-storage
export SAGE_TEST_DSN=postgresql://sage_app:app@localhost:5432/sage_dev
PYTHONPATH=src pytest tests/test_stats_endpoint.py -v
```

**Manual:** `curl /api/v1/stats` — response must **not** contain `database_size_total`.

## Definition of done

- [ ] Response has `profile_storage_bytes` (integer)
- [ ] No `database_size_total` field
- [ ] Seeding a fact increases byte count for that profile
- [ ] Tests pass with live DB

## Related docs

- [`docs/napmem/pr-r-s3-stats-scoped.md`](docs/napmem/pr-r-s3-stats-scoped.md)
- [`docs/napmem/FIX_PLAN_R2.md`](docs/napmem/FIX_PLAN_R2.md) — F-R-S3 (in PR #32)
- Merge after **#23** (independent, but follow Round 2 order)
