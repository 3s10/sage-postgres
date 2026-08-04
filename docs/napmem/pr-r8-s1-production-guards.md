# Fix R8-S1: Production startup guards

**Issue ID:** R8-S1  
**Branch:** `fix/r8-s1-production-guards`  
**Source:** Adversarial review R8 (2026-08-03)

## Problem

Three operator foot-guns were only logged as warnings in production:

| Misconfiguration | Risk |
|---|---|
| `SAGE_PII_POLICY=off` | SSNs, API keys, JWTs persist and re-enter agent context |
| `SAGE_VERIFY_STORE_EMBEDDINGS=off` | Client can store mismatched text/embedding → retrieval poisoning |
| `SAGE_HOST=0.0.0.0` | Bearer tokens on cleartext HTTP if nginx TLS is skipped |
| `budget_chars=0` on `/memory/context` | Uncapped export / resource exhaustion (50 × 1 MiB messages) |

## Fix

1. **`_assert_production_config()`** — runs at import when `SAGE_ENV=production`; `SystemExit` on any forbidden combo.
2. **`memory_context`** — returns HTTP 400 when `budget_chars=0` in production (dev/staging keep the escape hatch).

## How to rebuild (junior dev)

**Step 1 — collect config at module top** (already exists): `SAGE_ENV`, `SAGE_HOST`, `SAGE_PII_POLICY`, embedding verify flag.

**Step 2 — add `_LOOPBACK_HOSTS` and `_assert_production_config()`** after logging setup, before route definitions. Call it once at import.

**Step 3 — in `memory_context`**, after auth and embedding validation, add:

```python
if SAGE_ENV == "production" and req.budget_chars == 0:
    raise HTTPException(status_code=400, detail="budget_chars=0 (uncapped) is not allowed in production")
```

## Verify

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests/test_production_guards.py -q
```

Live DB (optional):

```powershell
$env:SAGE_TEST_DSN = "postgresql://sage_app@localhost/sage_test"
python -m pytest tests/test_production_guards.py::test_production_rejects_uncapped_context -q
```

## Definition of done

- [ ] Server refuses to start in production with PII off, verify off, or non-loopback bind
- [ ] `/memory/context` with `budget_chars=0` returns 400 in production
- [ ] Development/staging behavior unchanged (`budget_chars=0` still uncapped)
- [ ] `tests/test_production_guards.py` passes
