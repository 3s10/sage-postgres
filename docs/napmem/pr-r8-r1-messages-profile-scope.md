# Fix R8-R1: Belt-and-braces profile scope on message endpoints

**Issue ID:** R8-R1  
**Branch:** `fix/r8-r1-messages-profile-scope`  
**Source:** R8 adversarial review — defense-in-depth on RLS-only queries

## Problem

`GET /conversations/{id}/messages` verified the conversation with `profile_id`, but the
message query filtered only by `conversation_id`. `POST .../messages` (append) locked the
conversation by id alone.

If RLS ever regressed, a connection-pool GUC leak occurred, or `BYPASSRLS` was mis-granted,
these endpoints would become cross-tenant IDOR without a second SQL guard.

## Fix

Add explicit `AND profile_id = $2::uuid` to:

1. `get_messages` — the `SELECT` from `messages`
2. `append_message` — conversation `FOR UPDATE` lookup and sequence `MAX` query

Pattern already used in `upload_attachment` and `memory_context`.

## How to rebuild (junior dev)

In both endpoints, after `authenticate()` returns `profile_id`:

```sql
-- get_messages
WHERE m.conversation_id = $1 AND m.profile_id = $2::uuid

-- append_message conversation lock
SELECT id FROM conversations WHERE id = $1 AND profile_id = $2 FOR UPDATE

-- append_message next sequence
SELECT COALESCE(MAX(sequence_number), 0) + 1 AS next_seq
FROM messages WHERE conversation_id = $1 AND profile_id = $2::uuid
```

Always pass `profile_id` from the auth layer — never from the request body.

## Verify

```powershell
$env:PYTHONPATH = "src"
$env:SAGE_TEST_DSN = "postgresql://sage_app@localhost/sage_test"
python -m pytest tests/test_tenant_http_isolation.py::test_cross_tenant_get_messages_blocked -q
python -m pytest tests/test_sync_turn.py -q
```

## Definition of done

- [ ] Cross-tenant GET messages returns 404
- [ ] Same-tenant append/get still works
- [ ] Every message SQL includes explicit `profile_id`
