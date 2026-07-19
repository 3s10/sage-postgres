## Summary

Fixes **R-R2**: caps episodic message `reasoning` field at 1 MiB (same as `content`).

## Problem (with example)

`AppendMessageRequest.content` had `max_length=1048576` but `reasoning` was unbounded. A client could POST multi-megabyte reasoning per message → DB bloat and slow prefetch.

## Fix

Add `max_length=1048576` to the `reasoning` pydantic field.

## Files changed

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | `AppendMessageRequest.reasoning` max length |
| `tests/test_server_security.py` | `test_reasoning_size_limit_enforced` |

## How to verify (junior dev)

```bash
git checkout fix/message-reasoning-max-length
$env:PYTHONPATH = "src"
python -m pytest tests/test_server_security.py::test_reasoning_size_limit_enforced -v
# Requires SAGE_TEST_DSN
```

## Definition of done

- [ ] Message with 2 MiB reasoning → HTTP 422
- [ ] Normal-sized reasoning still accepted
- [ ] No change to content limit behavior

## Related docs

- [`docs/napmem/pr-r-r2-reasoning-max.md`](docs/napmem/pr-r-r2-reasoning-max.md)
