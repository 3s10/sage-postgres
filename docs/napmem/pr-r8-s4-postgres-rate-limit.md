# R8-S4: Postgres-backed shared rate limits

**Branch:** `feat/r8-s4-postgres-rate-limit`

## Problem

In-memory rate limits are per-process. Multiple uvicorn workers or replicas multiply
the effective limit.

## Fix

- `schema/16_rate_limit.sql` — `rate_limit_hits` table
- `src/sage_rate_limit.py` — `memory` (default) or `postgres` backend
- `src/sage_config.py` — `SAGE_RATE_LIMIT_BACKEND` + `validate_workers()` (requires #68)
- `SAGE_RATE_LIMIT_BACKEND=postgres` enables `SAGE_WORKERS > 1`

Depends on **#68** (`sage_config`) and **#59** (production guards). Worker/backend
validation is centralized in `sage_config.validate_workers()` — not duplicated in the server.

No Redis dependency — uses existing Postgres.

## Verify

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_rate_limit.py -q
```

Deploy: add `16_rate_limit.sql` via `schema/deploy_schema.sh`.
