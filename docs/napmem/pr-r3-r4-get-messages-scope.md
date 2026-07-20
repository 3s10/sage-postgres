# Fix R3-R4: Belt-and-braces profile scope on get_messages

**Issue ID:** R3-R4  
**Branch:** `fix/get-messages-profile-scope`

## Problem

`GET /conversations/{id}/messages` verified conversation existence with `WHERE id = $1` only, relying solely on RLS. A future RLS regression could expose cross-tenant messages (IDOR).

## Fix

Add `AND profile_id = $2` to the conversation lookup (same pattern as attachment upload).

## Verify

```bash
$env:PYTHONPATH = "src"
python -m pytest tests/test_tenant_http_isolation.py::test_cross_tenant_get_messages_blocked -q
```

Requires `SAGE_TEST_DSN` and `SAGE_SCHEMA_DSN`.

## Definition of done

- [ ] Cross-tenant GET messages returns 404
- [ ] Same-tenant GET still works (existing tests)
- [ ] Explicit `profile_id` in conversation lookup SQL
