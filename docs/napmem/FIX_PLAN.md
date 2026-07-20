# NapMem Fix Plan

**Date:** 2026-07-19  
**Repo:** `3s10/sage-postgres` @ `bc3c2d5` (Round 1 — **COMPLETE**)  
**Round 2 fixes:** see [`FIX_PLAN_R2.md`](FIX_PLAN_R2.md) (PRs #23–#31)  
**Source:** [`ADVERSARIAL_REVIEW.md`](ADVERSARIAL_REVIEW.md), [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md)

> **Implementers:** Round 1 → [`JUNIOR_DEV_FULL_GUIDE.md`](JUNIOR_DEV_FULL_GUIDE.md) (complete).  
> **Round 2 → [`JUNIOR_DEV_FULL_GUIDE_R2.md`](JUNIOR_DEV_FULL_GUIDE_R2.md)**

Each item follows: **verify → fix → definition of done → test**.

Priority order: **P0 blockers** (C1–C3, S-H1) → **P1 before worker/tools** (C2 alt, I1–I6, S-H2) → **P2 CI/docs** (I7–I8, D*).

---

## P0 — Blockers

### F-C1 — NapMem schema in standard deploy + CI gate

| | |
|---|---|
| **Issue** | C1, I8 |
| **Component** | `schema/deploy_schema.sh`, `tests/gate_01_schema_verify.py`, `schema/verify_schema.sql` |

**Verify it's real**

```bash
# Fresh DB or disposable schema
bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage_test"
psql "postgresql://postgres@localhost/sage_test" -c "\d facts" | grep status
# Expect: no status column → migration 10 not applied

grep -E '09_|10_|11_' schema/deploy_schema.sh || echo "MISSING"
```

**Fix**

1. Append `09_fts.sql`, `10_records.sql`, `11_tracks.sql` to `deploy_schema.sh` `FILES` array (after `08_retention.sql`, before `07_roles` is already applied — keep order: 09–11 after 08, roles unchanged).
2. Extend `REQUIRED_TABLES` with `consolidation_state`, `topic_tracks`.
3. Add gate checks for columns `facts.status`, `facts.source_message_ids`, `conversations.hermes_session_id` (or extend `verify_schema.sql`).

**Fixed looks like**

- Single command `bash schema/deploy_schema.sh` produces a NapMem-capable database.
- `python tests/gate_01_schema_verify.py` fails if `09`–`11` not applied.
- CI job “Run schema verification gate” exercises NapMem tables.

**Test**

```bash
# CI-equivalent
createdb sage_ci_test && bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage_ci_test"
SAGE_DSN=postgresql://sage_app:app@localhost/sage_ci_test SAGE_GATES_REQUIRE_LIVE=1 python tests/gate_01_schema_verify.py
pytest tests/test_hybrid_search.py -q  # needs 09_fts
```

---

### F-C2 — Worker profile enumeration without `SELECT profiles`

| | |
|---|---|
| **Issue** | C2, S-H2 |
| **Component** | `src/sage_consolidate.py`, `schema/07_roles.sql` or new SECURITY DEFINER function |

**Verify it's real**

```bash
# As sage_app (typical SAGE_DSN)
psql "$SAGE_DSN" -c "SELECT id FROM profiles"
# Expect: permission denied

SAGE_DSN="$SAGE_DSN" python -m sage_consolidate --once
# Expect: empty cycle or error fetching profiles
```

**Fix (pick one — prefer A)**

**A. SECURITY DEFINER function (minimal privilege)**

```sql
CREATE OR REPLACE FUNCTION list_profile_ids()
RETURNS SETOF UUID
LANGUAGE sql SECURITY DEFINER SET search_path = public
AS $$ SELECT id FROM profiles ORDER BY id; $$;
REVOKE ALL ON FUNCTION list_profile_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION list_profile_ids() TO sage_app;
```

Worker: `SELECT * FROM list_profile_ids()`.

**B. Separate worker role** `sage_worker` with `SELECT id FROM profiles` only (+ existing app grants). Document `SAGE_WORKER_DSN` in RUNBOOK.

**Fixed looks like**

- Worker starts with documented DSN, logs one line per profile processed.
- `sage_app` still cannot `SELECT api_key_hash` from `profiles`.

**Test**

```bash
SAGE_DSN=postgresql://sage_app:app@localhost:5432/sage_ci python -m sage_consolidate --once
# Expect: profile UUIDs logged, no permission error

pytest tests/test_consolidate_unit.py -q
# Add: test_run_cycle_lists_profiles_mock or integration with list_profile_ids()
```

---

### F-C3 — Conversation ensure + `hermes_session_id` column

| | |
|---|---|
| **Issue** | C3, I5 |
| **Component** | `src/sage_mcp_server.py`, `client/hermes/memory_provider/__init__.py` |

**Verify it's real**

```sql
-- After a few Hermes turns with dual-write on
SELECT id, hermes_session_id, metadata->>'hermes_session_id', started_at
FROM conversations
WHERE profile_id = '<profile>'
ORDER BY started_at DESC LIMIT 10;
-- Expect today: hermes_session_id NULL, metadata populated, multiple rows per session
```

**Fix**

1. Add `POST /api/v1/conversations/ensure` body: `{ "hermes_session_id": str, "title"?, "source"?, "metadata"? }`.
2. Upsert: `INSERT ... ON CONFLICT (hermes_session_id, profile_id) DO UPDATE SET updated_at = NOW() RETURNING id`.
3. Extend `CreateConversationRequest` optional `hermes_session_id` on existing POST (backward compatible).
4. Client `_ensure_conversation`: call `/conversations/ensure` with top-level `hermes_session_id`; reset `_conversation_id` in `initialize()` when `session_id` changes.

**Fixed looks like**

- One conversation row per `(profile_id, hermes_session_id)`.
- Prefetch `conversation_id` stable across provider re-init within same session.
- Restarting agent reuses same conversation via ensure.

**Test**

```bash
pytest tests/test_sync_turn.py tests/test_prefetch_budget.py -q
# Add: test_ensure_conversation_idempotent — two POST ensure same session → same UUID
# Add: test_initialize_resets_conversation_on_new_session
```

Manual:

```bash
curl -X POST .../conversations/ensure -d '{"hermes_session_id":"sess-abc","source":"test"}'
curl -X POST .../conversations/ensure -d '{"hermes_session_id":"sess-abc","source":"test"}'
# Same conversation_id both times
```

---

### F-S-H1 — Auth-failure rate limit uses real client IP

| | |
|---|---|
| **Issue** | S-H1 (security) |
| **Component** | `src/sage_mcp_server.py::_record_auth_failure`, nginx config docs |

**Verify it's real**

Deploy behind nginx; send requests with bad API keys from two different external clients. Observe server logs / rate-limit behavior — both hit same `127.0.0.1` bucket.

**Fix**

- Read `X-Forwarded-For` first hop (or `X-Real-IP`) when `request.client.host` is loopback.
- Document trusted proxy CIDR in `docs/DEPLOYMENT.md`.
- Cap distinct keys in rate-limit map (existing sweep helps).

**Fixed looks like**

- Failed auth from IP A does not block IP B.
- Direct uvicorn (no proxy) still rate-limits by `request.client.host`.

**Test**

```bash
pytest tests/test_server_security.py -q
# Add: test_auth_failure_rate_limit_uses_forwarded_for
```

---

## P1 — Before worker quality gate / Phase 4 enablement

### F-I1 — Checkpoint cursor `(created_at, message_id)`

**Verify:** Insert two messages with identical `created_at`; confirm worker skips or double-processes one.

**Fix:** Add `last_message_id UUID` to `consolidation_state`; fetch turns with `(created_at, id) > (cursor_ts, cursor_id)`.

**Done:** Crash mid-batch resumes without gap or duplicate extraction (unit test with mocked turns).

**Test:** `tests/test_consolidate_unit.py::test_checkpoint_tiebreak`

---

### F-I2 — Reconcile skip without target

**Verify:** Mock LLM verdict `{"action":"skip"}` with no `target_id`; observe duplicate store.

**Fix:** Treat `skip` without resolvable target as `skipped` (no store) OR pick highest-similarity candidate; log warning.

**Done:** No new row inserted on skip verdict; stats count `skipped`.

**Test:** `tests/test_consolidate_unit.py::test_skip_without_target_no_duplicate`

---

### F-I3 — Phase 4 two-call hard cap

**Verify:** Grep `handle_tool_call` — no counter. Prompt says 4.

**Fix:**

1. `self._tool_calls_this_turn = 0` reset at start of each agent turn (hook: document where Hermes calls provider — likely before model invocation; if no hook, reset in `handle_tool_call` first call and in `prefetch`/`sync_turn` as proxy).
2. In `handle_tool_call`: if count ≥ 2, return `{"error":"memory tool budget exhausted"}`.
3. Align `system_prompt_block` to **2** calls.

**Done:** Third tool call in one turn returns error JSON; passive tier unchanged.

**Test:** `tests/test_tools_and_profile.py::test_tool_call_hard_cap`

---

### F-I4 — Profile counter only resets on success

**Verify:** Mock `refresh_profile_doc` to raise / return early; counter still zeroed.

**Fix:** Only `UPDATE ... records_since_profile_update = 0` when doc actually updated (return bool from `refresh_profile_doc`).

**Done:** Failed refresh leaves counter ≥ threshold; retries next cycle.

**Test:** unit test in `test_consolidate_unit.py`

---

### F-I5 — Session change clears conversation cache

**Fix:** In `initialize`, set `self._conversation_id = None` (and optionally compare `session_id` to `self._session_id`).

**Done:** New session gets new ensure call.

**Test:** `test_initialize_resets_conversation_on_new_session`

---

### F-I6 — `memory_retrieve` returns lifecycle fields

**Fix:** Add `status`, `superseded_by`, `source_message_ids` to JSON response.

**Done:** Superseded fact returns `"status":"superseded"` and pointer id.

**Test:** extend `tests/test_tenant_http_isolation.py` or new retrieve test

---

### F-S-H2 — Worker role documentation + least privilege

If F-C2 option B: document in RUNBOOK Step 4 env block. If option A: document function in schema migration.

**Done:** RUNBOOK shows exact DSN/env for worker; security review item closed.

---

## P2 — CI, docs, ops

### F-I7 — NapMem tests in CI

**Fix:** Add to `.github/workflows/ci.yml`:

```yaml
pytest tests/test_hybrid_search.py tests/test_consolidate_unit.py \
  tests/test_sync_turn.py tests/test_tools_and_profile.py \
  tests/test_prefetch_budget.py tests/test_stats_endpoint.py \
  tests/test_sage_llm.py tests/test_phase0_harness.py -v --tb=short
```

Run after schema deploy step (needs live DB for some; mark skips if not).

**Done:** CI failure on NapMem regression.

---

### F-D1–D5 — Documentation sync

| ID | Action |
|---|---|
| D1 | PRD status → *Active*; SHA → `bc3c2d5` |
| D2 | Fill success metrics from `baseline.md` |
| D3 | RUNBOOK state header → current commit |
| D4 | README links to `docs/napmem/` |
| D5 | phase4 doc notes cap implementation status |

**Done:** Document map in PRD lists ADVERSARIAL_REVIEW, FIX_PLAN, SECURITY_REVIEW.

---

## Execution schedule (suggested)

| Week | Items | Unblocks |
|---|---|---|
| 1 | F-C1, F-C3, F-I5, F-I7 (partial) | CI truth; episodic correctness |
| 1 | F-C2, F-S-H1 | Worker Step 4; auth hardening |
| 2 | F-I1, F-I2, F-I4, F-I6 | Worker quality; API completeness |
| 2 | Extraction spike (RUNBOOK Step 3) | Human gate for 2b |
| 3 | F-I3 before any `SAGE_TOOL_TIER=full` | Phase 4 enablement |
| 4+ | Phase 5 harness vs baseline | Ship verdict in `results.md` |

---

## Phase 5 regression checklist (after fixes)

Run unchanged from `phase5_verification.md`:

```bash
python scripts/bench_memory.py --mode prefetch --iterations 100
python scripts/eval_retrieval.py --out docs/napmem/final-retrieval.json
psql "$SAGE_SCHEMA_DSN" -f scripts/report_storage.sql
python tests/run_all_gates.py --require-live
pytest tests/test_phase0_harness.py tests/test_hybrid_search.py tests/test_consolidate_unit.py -q
```

**Pass criteria (unchanged from PRD):** hit@5 ≥ baseline + 15% relative; empty-correct ≥ 90%; prefetch p95 within ±10%; worker checkpoint test green; ≤2 tool calls/turn when tier=full.

---

## Round 3 (2026-07-20 @ `fd14363`)

Post-Round 2 adversarial review. **15 fix PRs + doc pack #48:**

- [`FIX_PLAN_R3.md`](FIX_PLAN_R3.md)
- [`JUNIOR_DEV_FULL_GUIDE_R3.md`](JUNIOR_DEV_FULL_GUIDE_R3.md)
- [`ADVERSARIAL_REVIEW_R3.md`](ADVERSARIAL_REVIEW_R3.md)

PRs [#33](https://github.com/3s10/sage-postgres/pull/33)–[#48](https://github.com/3s10/sage-postgres/pull/48).
