## Summary

- Add explicit `profile_id` predicates to `get_messages` and `append_message` SQL
- Defense-in-depth: tenant isolation must not rely on RLS alone at the HTTP layer

## Test plan

- [ ] `pytest tests/test_tenant_http_isolation.py::test_cross_tenant_get_messages_blocked -q` (live DB)
- [ ] `pytest tests/test_sync_turn.py -q`
