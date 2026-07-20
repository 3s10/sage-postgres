# NapMem Fix Tasks — Junior Developer Guide

> **Start here for the full handoff:** [`JUNIOR_DEV_FULL_GUIDE.md`](JUNIOR_DEV_FULL_GUIDE.md) — background, architecture, step-by-step fixes, verification, troubleshooting.

> **Round 2 open:** [`JUNIOR_DEV_TASKS_R2.md`](JUNIOR_DEV_TASKS_R2.md) — PRs #23–#31

**Read first:** [`ADVERSARIAL_REVIEW_R2.md`](ADVERSARIAL_REVIEW_R2.md) (Round 2), [`FIX_PLAN_R2.md`](FIX_PLAN_R2.md)

Each task below is one pull request. Work **top to bottom** — later tasks depend on earlier ones.

## Merge order — ✅ ALL MERGED 2026-07-19

| Order | PR | Issue | Status |
|---|---|---|---|
| 1 | [#14](https://github.com/3s10/sage-postgres/pull/14) | #8 | ✅ merged `c508f1b` |
| 2 | [#17](https://github.com/3s10/sage-postgres/pull/17) | #11 | ✅ merged `bd03e1d` |
| 3 | [#20](https://github.com/3s10/sage-postgres/pull/20) (recreated from #15) | #9 | ✅ merged `8dcb81e` |
| 4 | [#21](https://github.com/3s10/sage-postgres/pull/21) (recreated from #16) | #10 | ✅ merged `9734a40` |
| 5 | [#22](https://github.com/3s10/sage-postgres/pull/22) (recreated from #18) | #12 | ✅ merged `a58be8d` |
| 6 | [#19](https://github.com/3s10/sage-postgres/pull/19) | #13 | ✅ merged `bd5631b` |

All six issues (#8–#13) auto-closed. Follow-up fix `09738bf`: profile-doc TTL
sentinel broke on low-uptime hosts — caught by the CI suite #14 enabled.

> Process note for future stacked trains: deleting a merged PR's branch CLOSES
> any open PRs based on it (that's why #15/#16/#18 became #20/#21/#22).
> Retarget children to `main` BEFORE deleting the parent branch.

**Branch naming:** `fix/napmem-<short-name>` (e.g. `fix/napmem-schema-ci`)

**Before every PR:**

```bash
cd sage-postgres
git pull --ff-only
python -m pytest tests/test_phase0_harness.py -q   # always
# After schema changes, also:
bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage_ci"  # or CI DSN
```

**PR template:** link the GitHub issue, list files changed, paste test command output.

---

## Task 1 — NapMem schema in standard deploy (C1) · [#8](https://github.com/3s10/sage-postgres/issues/8) · [PR #14](https://github.com/3s10/sage-postgres/pull/14)

**Goal:** Fresh `deploy_schema.sh` installs hybrid search + worker + tracks tables. CI gate catches missing migrations.

### Files to edit

| File | Change |
|---|---|
| `schema/deploy_schema.sh` | Add `09_fts.sql`, `10_records.sql`, `11_tracks.sql` after `08_retention.sql` |
| `tests/gate_01_schema_verify.py` | Add `consolidation_state`, `topic_tracks` to `REQUIRED_TABLES` |
| `schema/verify_schema.sql` | Optional: assert `facts.status` column exists |

### Step-by-step

1. Open `schema/deploy_schema.sh`. The `FILES` array ends at `08_retention.sql`. Append:
   ```bash
   09_fts.sql
   10_records.sql
   11_tracks.sql
   ```
   Keep order: 09 before 10 before 11 (10 adds columns 09 may reference indirectly via facts).

2. Open `tests/gate_01_schema_verify.py`. Extend `REQUIRED_TABLES`:
   ```python
   REQUIRED_TABLES = [
       "profiles", "nodes", "edges", "facts", "fact_embeddings_384",
       "conversations", "messages", "message_attachments", "feedback",
       "migration_state", "consolidation_state", "topic_tracks",
   ]
   ```

3. Run locally (needs Postgres):
   ```bash
   createdb sage_test_deploy  # once
   bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage_test_deploy"
   psql "postgresql://postgres@localhost/sage_test_deploy" -c "\d facts" | findstr status
   SAGE_DSN=postgresql://sage_app:app@localhost/sage_test_deploy SAGE_GATES_REQUIRE_LIVE=1 python tests/gate_01_schema_verify.py
   ```

### Done when

- [ ] Single deploy script creates all NapMem objects
- [ ] `gate_01` fails if 09–11 removed
- [ ] CI workflow unchanged but passes with existing Postgres service container

### Do not

- Re-run `07_roles.sql` on existing prod (roles not idempotent) — deploy script already handles this; prod uses `deploy_sage_host.sh` for incremental NapMem only.

---

## Task 2 — Worker profile list without full `profiles` access (C2) · [#9](https://github.com/3s10/sage-postgres/issues/9) · [PR #15](https://github.com/3s10/sage-postgres/pull/15)

**Goal:** Worker uses `SAGE_DSN` (sage_app) and still discovers all profile UUIDs.

### Files to edit

| File | Change |
|---|---|
| `schema/12_worker_helpers.sql` | **New file** — `list_profile_ids()` SECURITY DEFINER function |
| `schema/deploy_schema.sh` | Add `12_worker_helpers.sql` after 11 |
| `src/sage_consolidate.py` | Replace `SELECT id FROM profiles` with `SELECT * FROM list_profile_ids()` |
| `tests/test_consolidate_unit.py` | Mock or assert SQL uses `list_profile_ids` |

### SQL to add (`schema/12_worker_helpers.sql`)

```sql
-- Worker needs profile UUIDs; sage_app must not read api_key_hash from profiles.
CREATE OR REPLACE FUNCTION list_profile_ids()
RETURNS SETOF UUID
LANGUAGE sql
SECURITY DEFINER
SET search_path = public
AS $$ SELECT id FROM profiles ORDER BY id; $$;

REVOKE ALL ON FUNCTION list_profile_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION list_profile_ids() TO sage_app;
```

### Python change (`sage_consolidate.py` ~line 596)

```python
# Before:
rows = await conn.fetch("SELECT id FROM profiles")
# After:
rows = await conn.fetch("SELECT list_profile_ids() AS id")
# Or: profile_ids = [str(x) for x in await conn.fetchval("SELECT array_agg(id) FROM (SELECT list_profile_ids() AS id) s") ...]
# Simplest:
profile_ids = [str(r[0]) for r in await conn.fetch("SELECT list_profile_ids()")]
```

Adjust to match asyncpg row shape (test which works: `fetch("SELECT list_profile_ids()")` returns one column).

### Done when

- [ ] `SAGE_DSN=postgresql://sage_app:... python -m sage_consolidate --once` logs profiles without permission error
- [ ] `psql $SAGE_DSN -c "SELECT api_key_hash FROM profiles LIMIT 1"` still **fails**

---

## Task 3 — Conversation ensure + session id (C3) · [#10](https://github.com/3s10/sage-postgres/issues/10) · [PR #16](https://github.com/3s10/sage-postgres/pull/16)

**Goal:** One episodic conversation per `(profile_id, hermes_session_id)`.

### Files to edit

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | New `POST /api/v1/conversations/ensure`; optional `hermes_session_id` on create |
| `src/sage_types.py` or inline model | `EnsureConversationRequest` pydantic model |
| `client/hermes/memory_provider/__init__.py` | Call ensure; reset `_conversation_id` in `initialize()` |
| `tests/test_sync_turn.py` | Idempotent ensure test |
| `tests/test_tenant_http_isolation.py` | Cross-tenant ensure blocked |

### Server endpoint sketch

```python
class EnsureConversationRequest(BaseModel):
    hermes_session_id: Annotated[str, Field(min_length=1, max_length=128)]
    title: Annotated[str | None, Field(default=None, max_length=256)]
    source: Annotated[str, Field(default="cli", max_length=64)]
    metadata: Annotated[dict, Field(default_factory=dict)]

@app.post("/api/v1/conversations/ensure")
async def ensure_conversation(request: Request, req: EnsureConversationRequest):
    profile_id = await authenticate(request)
    await check_rate_limit(profile_id)
    # UPSERT on (hermes_session_id, profile_id), RETURNING id
```

Use `INSERT ... ON CONFLICT (hermes_session_id, profile_id) DO UPDATE SET updated_at = NOW() RETURNING id`.

### Client change (`_ensure_conversation`)

```python
data = _request(self._cfg, "POST", "/api/v1/conversations/ensure", {
    "hermes_session_id": session_id or "default",
    "title": f"hermes {session_id or 'session'}",
    "source": self._agent_id,
    "metadata": {},
})
```

In `initialize()`:
```python
self._conversation_id = None  # new session → new ensure
self._session_id = session_id
```

### Done when

- [ ] Two ensure calls with same `hermes_session_id` return same `conversation_id`
- [ ] SQL shows `hermes_session_id` column populated (not only metadata)
- [ ] `pytest tests/test_sync_turn.py -q` green

---

## Task 4 — Auth rate limit real client IP (S-H1) · [#11](https://github.com/3s10/sage-postgres/issues/11) · [PR #17](https://github.com/3s10/sage-postgres/pull/17)

**Goal:** Failed auth from IP A does not throttle IP B when behind nginx.

### File

`src/sage_mcp_server.py` — add helper:

```python
def _client_ip(request: Request) -> str:
    if request.client and request.client.host not in ("127.0.0.1", "::1"):
        return request.client.host
    forwarded = request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
```

Use `_client_ip(request)` in `_record_auth_failure` and `_check_auth_failure_limit`.

### Test

Add to `tests/test_server_security.py`:

```python
def test_auth_failure_uses_x_forwarded_for(client):
    # Two requests with different X-Forwarded-For should not share bucket
    ...
```

### Done when

- [ ] Test passes
- [ ] `docs/DEPLOYMENT.md` mentions nginx must set `X-Real-IP` or `X-Forwarded-For`

---

## Task 5 — Checkpoint message-id tie-break (I1) · [#13](https://github.com/3s10/sage-postgres/issues/13) · [PR #19](https://github.com/3s10/sage-postgres/pull/19)

**Files:** `schema/10_records.sql` (or new migration `12` if 10 already deployed everywhere — prefer additive column in new `12_checkpoint_message_id.sql`), `sage_consolidate.py`

Add `last_message_id UUID` to `consolidation_state`. Fetch turns with:
```sql
WHERE (m.created_at, m.id) > ($since_ts, $since_id)
ORDER BY m.created_at, m.id
```

Update checkpoint to `(max created_at, max id)` of processed batch.

---

## Task 6 — Reconcile skip without duplicate (I2) · part of [#12](https://github.com/3s10/sage-postgres/issues/12) · [PR #18](https://github.com/3s10/sage-postgres/pull/18)

**File:** `src/sage_consolidate.py` — in `reconcile_record`:

```python
if action == "skip":
    if target:
        return "skipped"
    logger.warning("skip without target_id; treating as skip (no store)")
    return "skipped"
```

Add test in `tests/test_consolidate_unit.py`.

---

## Task 7 — Tool 2-call hard cap (I3) · part of [#12](https://github.com/3s10/sage-postgres/issues/12) · [PR #18](https://github.com/3s10/sage-postgres/pull/18)

**File:** `client/hermes/memory_provider/__init__.py`

1. Add `self._tool_calls_this_turn = 0`
2. Reset in `sync_turn` (start of turn) or document Hermes hook if one exists
3. In `handle_tool_call`: if `self._tool_calls_this_turn >= 2`: return error JSON; else increment
4. Change prompt text from **4** to **2** in `system_prompt_block`

Test: `tests/test_tools_and_profile.py::test_tool_call_hard_cap`

---

## Task 8 — Profile counter + retrieve fields (I4, I6) · part of [#12](https://github.com/3s10/sage-postgres/issues/12) · [PR #18](https://github.com/3s10/sage-postgres/pull/18)

**I4:** `refresh_profile_doc` returns `bool`; only zero counter on `True`.

**I6:** Add to `memory_retrieve` response:
```python
"status": row["status"],
"superseded_by": str(row["superseded_by"]) if row["superseded_by"] else None,
"source_message_ids": [str(x) for x in (row["source_message_ids"] or [])],
```

Requires `10_records.sql` applied.

---

## Task 9 — NapMem tests in CI (I7) · included in [#8](https://github.com/3s10/sage-postgres/issues/8) · [PR #14](https://github.com/3s10/sage-postgres/pull/14)

**File:** `.github/workflows/ci.yml` — after security pytest, add:

```yaml
- name: Run NapMem pytest suite
  env:
    SAGE_DSN: postgresql://sage_app:app@localhost:5432/sage_ci
  run: |
    PYTHONPATH=src pytest tests/test_hybrid_search.py tests/test_consolidate_unit.py \
      tests/test_sync_turn.py tests/test_tools_and_profile.py tests/test_prefetch_budget.py \
      tests/test_stats_endpoint.py tests/test_sage_llm.py tests/test_phase0_harness.py \
      -v --tb=short
```

Depends on Task 1 (schema in CI deploy).

---

## Getting help

| Question | Where to look |
|---|---|
| What does "fixed" mean? | `FIX_PLAN.md` for that ID |
| Why are we doing this? | `ADVERSARIAL_REVIEW.md` |
| Security constraints | `SECURITY_REVIEW.md` |
| Deploy order | `RUNBOOK.md` |
| Phase specs | `phase2_records.md`, `phase4_navigation.md` |

**Do not merge worker (Step 4) until Tasks 1–3 are on `main`.**
