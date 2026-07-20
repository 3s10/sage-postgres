## Summary

Fixes **R3-R4**: `get_messages` conversation lookup includes explicit `profile_id`.

## Definition of done

- [ ] Cross-tenant GET → 404
- [ ] `test_cross_tenant_get_messages_blocked` passes with live DB

## Related docs

- [`docs/napmem/pr-r3-r4-get-messages-scope.md`](docs/napmem/pr-r3-r4-get-messages-scope.md)
