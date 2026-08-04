# R8 Junior Dev Tasks

Checklist for implementing the Round 8 fix train. Full explanations in
[`JUNIOR_DEV_FULL_GUIDE_R8.md`](JUNIOR_DEV_FULL_GUIDE_R8.md).

## Before you start

- [ ] Repo cloned, `main` at `78119cb` or later
- [ ] Read [`FIX_PLAN_R8.md`](FIX_PLAN_R8.md) merge order
- [ ] `PYTHONPATH=src` in your shell
- [ ] jCodemunch indexed: `index_folder` on repo root

## PR #59 — R8-S1 Production guards

- [ ] Branch `fix/r8-s1-production-guards` from `main`
- [ ] Add `_assert_production_config()` in `src/sage_mcp_server.py`
- [ ] Reject `budget_chars=0` in `memory_context` when production
- [ ] Add `tests/test_production_guards.py`
- [ ] Run `pytest tests/test_production_guards.py -q`
- [ ] Open PR with body from `docs/napmem/pr-bodies/pr-59-body.md`

## PR #60 — R8-R1 Message profile scope

- [ ] Branch `fix/r8-r1-messages-profile-scope`
- [ ] Add `profile_id` to `get_messages` and `append_message` SQL
- [ ] Run tenant isolation test (live DB)
- [ ] Open PR

## PR #61 — R8-S2 Store zero embedding

- [ ] Branch `fix/r8-s2-store-zero-embedding`
- [ ] Call `_validate_search_embedding` on store + batch_store
- [ ] Extend `tests/test_store_embedding_guard.py`
- [ ] Open PR

## PR #62 — R8-H1 Hermes client

- [ ] Branch `fix/r8-h1-hermes-client-hardening`
- [ ] Add `_check_env_file_permissions()` in memory provider
- [ ] Add `_UNTRUSTED_PROFILE_BANNER` to profile doc prefetch
- [ ] Add `tests/test_hermes_client_hardening.py`
- [ ] Open PR

## PR #63 — Docs pack

- [ ] Branch `docs/r8-adversarial-review-pack`
- [ ] Add `reviews/ADVERSARIAL_REVIEW_R8.md`
- [ ] Add this guide + FIX_PLAN_R8
- [ ] Update `reviews/README.md`
- [ ] Open PR (merge last)

## Production verification

- [ ] `tests/run_all_gates.py --require-live` on deployment server
- [ ] `hermes memory status` shows `sage-postgres` available
- [ ] One turn writes to SAGE and prefetch returns context
