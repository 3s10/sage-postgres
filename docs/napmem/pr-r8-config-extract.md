# PR: Extract `sage_config.py` (R8 refactor)

## Why

Startup guards and environment parsing lived inline in `sage_mcp_server.py` (~80 lines). That made the server module harder to test in isolation and duplicated concerns across upcoming PRs (#59 production guards, #65 Postgres rate limits).

## What changed

- New `src/sage_config.py` — DSN/env parsing, production fail-closed guards (`assert_production_config`), worker/backend validation (`validate_workers`).
- `sage_mcp_server.py` imports constants from `sage_config` instead of defining them inline.
- `tests/test_sage_config.py` — unit tests for guards and worker validation.
- `tests/test_module_reload.py` — reloads `sage_config` stack (guards moved).

## Merge notes

- **#59** (`fix/r8-s1-production-guards`): moves `_assert_production_config` into server; this PR moves it to `sage_config.assert_production_config`. Rebase #59 onto this or drop duplicate guard code when merging.
- **#65** (`feat/r8-s4-postgres-rate-limit`): adds `sage_rate_limit.py`; `SAGE_RATE_LIMIT_BACKEND=postgres` unlocks `SAGE_WORKERS > 1`. This PR pre-wires `validate_workers()` for that backend.

## Verify

```bash
PYTHONPATH=src pytest tests/test_sage_config.py tests/test_module_reload.py -q
```
