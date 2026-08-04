# R8-S3: IoC-only API key response (no scheduled rotation)

**Issue ID:** R8-S3  
**Branch:** `feat/r8-s3-api-key-rotation`

## Policy

Change API keys **only on indication of compromise (IoC)**, not on a calendar or for hygiene.
This matches standard incident-response practice: rotation after exposure, not proactive churn.

## Implementation

- **`scripts/sage_admin.py`** — schema-owner CLI only (uses `SAGE_SCHEMA_DSN`)
  - `profiles list` — id, name, prefix (never hash)
  - `profiles create` — initial provisioning (not IoC)
  - `profiles compromise-response --confirm-ioc --reason "..."` — reissue key after IoC
  - `--revoke-only` — immediate lockout without printing a new key
- **`docs/SECRET_COMPROMISE_RUNBOOK.md`** — IoC examples, procedure, anti-patterns
- **No HTTP rotate endpoint** — stolen bearer tokens must not be able to rotate themselves

Audit: `metadata.key_events[]` on the profile + stdout line `ioc_key_response ...`.

## Verify

```powershell
$env:PYTHONPATH = "scripts"
python -m pytest tests/test_sage_admin.py -q
python scripts/sage_admin.py profiles compromise-response --profile 00000000-0000-4000-8000-000000000001 --reason test
# expect exit 2 without --confirm-ioc
```

Live (schema owner DSN):

```bash
python scripts/sage_admin.py profiles list
```

## Definition of done

- [ ] Without `--confirm-ioc`, compromise-response exits 2 with policy message
- [ ] With `--confirm-ioc`, updates prefix+hash and prints new key once (unless revoke-only)
- [ ] Runbook documents valid IoC vs invalid reasons
