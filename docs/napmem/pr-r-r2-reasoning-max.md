# Fix R-R2: Cap message reasoning field size

**Issue ID:** R-R2  
**Branch:** `fix/message-reasoning-max-length`

## Problem

`AppendMessageRequest.content` is capped at 1 MiB but `reasoning` was unbounded,
allowing huge DB writes per message.

## Fix

Add `max_length=1048576` to the `reasoning` pydantic field (same as `content`).

## Verify

POST a message with 2 MiB `reasoning` → expect HTTP 422.

```bash
PYTHONPATH=src pytest tests/test_server_security.py -q
```
