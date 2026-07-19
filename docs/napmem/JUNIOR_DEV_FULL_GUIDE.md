# NapMem Fix Guide — Complete Handoff for Junior Developers

**Repo:** [3s10/sage-postgres](https://github.com/3s10/sage-postgres)  
**Audit date:** 2026-07-19 @ `bc3c2d5`  
**Status:** ✅ **Round 1 COMPLETE 2026-07-19** — issues #8–#13 closed.  
**Round 2:** **OPEN** — see [`JUNIOR_DEV_FULL_GUIDE_R2.md`](JUNIOR_DEV_FULL_GUIDE_R2.md) and PRs [#23–#31](https://github.com/3s10/sage-postgres/pulls).

This document is the **Round 1 handoff** (preserved as reference). For new work, use the R2 guide.

> **PR renumbering:** #15 → **#20**, #16 → **#21**, #18 → **#22** (the originals were
> auto-closed when their stacked base branch was deleted at #14's merge — retarget
> children to `main` BEFORE deleting a parent branch). Old numbers below refer to
> the same branches/content as their replacements.

This document is the **single handoff** a junior developer needs. It explains *what* is broken, *why* it matters, *exactly which files to change*, *how to verify*, and *when you are done*.

---

## Table of contents

1. [Background — what you are fixing](#1-background--what-you-are-fixing)
2. [Dev environment setup](#2-dev-environment-setup)
3. [How the NapMem pieces fit together](#3-how-the-napmem-pieces-fit-together)
4. [Merge order and PR map](#4-merge-order-and-pr-map)
5. [Issue-by-issue walkthrough](#5-issue-by-issue-walkthrough)
6. [After all PRs merge](#6-after-all-prs-merge)
7. [Troubleshooting](#7-troubleshooting)
8. [Related documents](#8-related-documents)

---

## 1. Background — what you are fixing

SAGE is a **shared PostgreSQL memory service** for AI agents (Hermes). The **NapMem** project adds a four-layer “memory pyramid”:

| Layer | What it is | Code |
|---|---|---|
| 1 | Raw conversations | `conversations` + `messages` tables |
| 2 | Typed, deduplicated facts | `sage_consolidate.py` worker + `facts` table |
| 3 | Topic tracks + profile doc | `topic_tracks`, `profiles.profile_doc` |
| 4 | Opt-in memory tools | `client/hermes/memory_provider/__init__.py` |

Phases 0–4 are **code-complete** on `main`, but an adversarial review found **blockers** that prevent:

- Reproducible fresh installs (schema gap)
- Running the consolidation worker with the normal database user (permissions)
- Correct episodic session tracking (duplicate conversations)
- Safe auth rate limiting behind nginx (shared IP bucket)

**Your job:** review, test, and merge the open fix PRs (or re-implement from this guide if a branch needs rework).

---

## 2. Dev environment setup

### Prerequisites

- Python 3.12+
- PostgreSQL 16 + pgvector (local or Docker)
- Git, `gh` CLI (optional but helpful)

### Clone and install

```bash
git clone https://github.com/3s10/sage-postgres.git
cd sage-postgres
pip install -r src/requirements-server.txt -r src/requirements-migrate.txt
pip install pytest pytest-asyncio httpx
```

### Local Postgres (Docker one-liner)

```bash
docker run -d --name sage-pg -e POSTGRES_PASSWORD=postgres -p 5432:5432 pgvector/pgvector:pg16
createdb -h localhost -U postgres sage_dev
bash schema/deploy_schema.sh "postgresql://postgres:postgres@localhost/sage_dev"
```

After PR #14 merges, the deploy script includes migrations `09`–`13`. Until then, on a fix branch:

```bash
git checkout fix/napmem-schema-ci
bash schema/deploy_schema.sh "postgresql://postgres:postgres@localhost/sage_dev"
```

### Run tests (no DB required for many)

```powershell
# Windows PowerShell
$env:PYTHONPATH = "src"
python -m pytest tests/test_sync_turn.py tests/test_consolidate_unit.py tests/test_tools_and_profile.py -q
```

### Run tests (with DB)

```bash
export SAGE_DSN=postgresql://sage_app:app@localhost:5432/sage_dev
export SAGE_TEST_DSN=$SAGE_DSN
export SAGE_SCHEMA_DSN=postgresql://postgres:postgres@localhost/sage_dev
python tests/gate_01_schema_verify.py
PYTHONPATH=src pytest tests/test_hybrid_search.py -q
```

---

## 3. How the NapMem pieces fit together

```
Hermes agent turn
    │
    ├─► prefetch() ──► POST /api/v1/memory/context  (read path, every turn)
    │
    └─► sync_turn() ──► POST /conversations/ensure  (write episodic layer 1)
                    └─► POST /conversations/{id}/messages  (user + assistant)
                    └─► POST /api/v1/memory/store  (legacy blob, dual-write)

Background (sage_consolidate worker, NOT in request path):
    reads messages after checkpoint
    ──► LLM extract typed records
    ──► reconcile vs existing facts
    ──► write facts + provenance
    ──► advance checkpoint in same transaction
```

**Key insight:** The worker and episodic path are **broken today** if:

1. Schema migrations `09`–`11` are missing from `deploy_schema.sh` → server crashes on `facts.status`
2. Worker cannot `SELECT id FROM profiles` as `sage_app` → worker never runs
3. Client creates conversations without `hermes_session_id` column → duplicate threads, broken recency

---

## 4. Merge order and PR map

Merge **in this order**. Do not enable the production worker (RUNBOOK Step 4) until PRs #14, #15, and #16 are on `main`.

| Step | PR | Issue | Branch | Blocks |
|---|---|---|---|---|
| 1 | [#14](https://github.com/3s10/sage-postgres/pull/14) | [#8](https://github.com/3s10/sage-postgres/issues/8) | `fix/napmem-schema-ci` | Everything NapMem in CI |
| 2 | [#17](https://github.com/3s10/sage-postgres/pull/17) | [#11](https://github.com/3s10/sage-postgres/issues/11) | `fix/auth-rate-limit-ip` | Nothing (independent) |
| 3 | [#15](https://github.com/3s10/sage-postgres/pull/15) | [#9](https://github.com/3s10/sage-postgres/issues/9) | `fix/worker-profile-list` | Worker Step 4 |
| 4 | [#16](https://github.com/3s10/sage-postgres/pull/16) | [#10](https://github.com/3s10/sage-postgres/issues/10) | `fix/conversation-ensure` | Episodic recency |
| 5 | [#18](https://github.com/3s10/sage-postgres/pull/18) | [#12](https://github.com/3s10/sage-postgres/issues/12) | `fix/napmem-p1-improvements` | Phase 4 tool enablement |
| 6 | [#19](https://github.com/3s10/sage-postgres/pull/19) | [#13](https://github.com/3s10/sage-postgres/issues/13) | `fix/checkpoint-message-id` | Worker correctness at scale |

**Note:** PRs #15, #16, #18, #19 currently target earlier fix branches. After #14 merges:

```bash
git checkout fix/worker-profile-list
git fetch origin
git rebase origin/main
git push --force-with-lease
# Then on GitHub: change PR base branch to main
```

---

## 5. Issue-by-issue walkthrough

---

### Issue #8 / PR #14 — NapMem schema in standard deploy (CRITICAL)

#### What's wrong

`schema/deploy_schema.sh` stops at `08_retention.sql`. NapMem needs `09_fts.sql`, `10_records.sql`, `11_tracks.sql`. Production uses `scripts/deploy_sage_host.sh` for these, but **CI and fresh installs do not** — so tests pass on CI without NapMem tables while production has them.

#### Why it matters

A developer following README instructions gets a database missing `facts.status`, `consolidation_state`, etc. The server code references those columns → runtime errors.

#### Files to change

| File | What to do |
|---|---|
| `schema/deploy_schema.sh` | Add `09_fts.sql`, `10_records.sql`, `11_tracks.sql` to `FILES` array after `08_retention.sql` |
| `tests/gate_01_schema_verify.py` | Add `consolidation_state`, `topic_tracks` to `REQUIRED_TABLES`; add RLS checks; verify `facts.status` column |
| `schema/verify_schema.sql` | Add new tables to the table list |
| `.github/workflows/ci.yml` | Add NapMem pytest step after schema deploy |

#### How to verify the bug exists (on old main)

```bash
grep 09_fts schema/deploy_schema.sh
# Empty → bug confirmed
```

#### How to verify the fix

```bash
bash schema/deploy_schema.sh "postgresql://postgres@localhost/sage_ci"
SAGE_DSN=postgresql://sage_app:app@localhost/sage_ci SAGE_GATES_REQUIRE_LIVE=1 python tests/gate_01_schema_verify.py
# Must print [Gate 01] PASSED
```

#### Definition of done

- [ ] One deploy script creates full NapMem schema
- [ ] CI runs `test_hybrid_search.py` and related NapMem tests
- [ ] `gate_01` fails if migration 10 is skipped

---

### Issue #9 / PR #15 — Worker profile enumeration (CRITICAL)

#### What's wrong

`sage_consolidate.py` line ~596 runs `SELECT id FROM profiles`. But `schema/07_roles.sql` revokes `SELECT ON profiles FROM sage_app`. The worker docstring says it uses `SAGE_DSN` (the app role).

#### Why it matters

The consolidation worker **cannot start** with the documented credentials. Operators might grant excessive privileges to “fix” it, exposing `api_key_hash`.

#### The fix pattern

Add a **SECURITY DEFINER** function that returns only UUIDs:

```sql
-- schema/12_worker_helpers.sql
CREATE OR REPLACE FUNCTION list_profile_ids()
RETURNS SETOF UUID
LANGUAGE sql SECURITY DEFINER SET search_path = public
AS $$ SELECT id FROM profiles ORDER BY id; $$;

REVOKE ALL ON FUNCTION list_profile_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION list_profile_ids() TO sage_app;
```

Python change in `run_cycle()`:

```python
profile_ids = [str(r["list_profile_ids"]) for r in await conn.fetch("SELECT list_profile_ids()")]
```

#### How to verify the bug

```bash
psql "$SAGE_DSN" -c "SELECT id FROM profiles"
# ERROR: permission denied for table profiles
```

#### How to verify the fix

```bash
psql "$SAGE_DSN" -c "SELECT list_profile_ids()"
# Returns UUID rows

psql "$SAGE_DSN" -c "SELECT api_key_hash FROM profiles LIMIT 1"
# Still ERROR — good

SAGE_DSN=... python -m sage_consolidate --once
# Logs profile processing, no permission error
```

#### Definition of done

- [ ] Worker runs with `sage_app` DSN
- [ ] `api_key_hash` still inaccessible to app role
- [ ] `gate_01` verifies `list_profile_ids` function exists

---

### Issue #10 / PR #16 — Conversation ensure (CRITICAL)

#### What's wrong

The Hermes client calls `POST /api/v1/conversations` and puts the session id in **metadata only**. The server never sets the `hermes_session_id` **column**. The schema has `UNIQUE(hermes_session_id, profile_id)`, but NULLs don't dedupe — **every restart creates a new conversation**.

#### Why it matters

Prefetch sends `conversation_id` to scope recency. Wrong/duplicate conversations → “what did we decide last turn?” retrieval fails.

#### The fix

**Server:** add `POST /api/v1/conversations/ensure`:

```python
INSERT INTO conversations (id, profile_id, hermes_session_id, title, source, metadata)
VALUES ($1, $2, $3, $4, $5, $6)
ON CONFLICT (hermes_session_id, profile_id) DO UPDATE SET updated_at = NOW()
RETURNING id
```

**Client** (`client/hermes/memory_provider/__init__.py`):

1. `_ensure_conversation()` calls `/conversations/ensure` with top-level `hermes_session_id`
2. `initialize()` clears `self._conversation_id` when `session_id` changes

#### How to verify the bug (production with dual-write on)

```sql
SELECT id, hermes_session_id, metadata->>'hermes_session_id', started_at
FROM conversations
WHERE profile_id = '<your-profile-uuid>'
ORDER BY started_at DESC LIMIT 10;
-- Expect: hermes_session_id NULL, multiple rows for same session
```

#### How to verify the fix

```bash
pytest tests/test_sync_turn.py -q
# Includes test_ensure_sends_hermes_session_id, test_initialize_resets_conversation_on_new_session

# Manual (replace URL and key):
curl -s -X POST https://host:8743/api/v1/conversations/ensure \
  -H "Authorization: Bearer $SAGE_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"hermes_session_id":"test-sess-1","source":"manual"}'
# Run twice → same conversation_id both times
```

#### Definition of done

- [ ] Column `hermes_session_id` populated on live path
- [ ] Idempotent ensure returns same UUID
- [ ] Session change triggers new ensure call

---

### Issue #11 / PR #17 — Auth rate limit IP (HIGH security)

#### What's wrong

`_record_auth_failure()` uses `request.client.host`. Behind nginx→uvicorn, that is always `127.0.0.1`. All failed auth attempts share one bucket → DoS for legitimate users.

#### The fix

Add `_client_ip(request)` that reads `X-Forwarded-For` / `X-Real-IP` when client is loopback. Use it in `check_auth_failures` and `_record_auth_failure`.

#### Files

- `src/sage_mcp_server.py` — helper + two call sites
- `tests/test_server_security.py` — unit tests with `starlette.requests.Request`

#### Verify fix

```bash
pytest tests/test_server_security.py::test_client_ip_uses_x_forwarded_for_on_loopback -q
```

#### Also update

Add one paragraph to `docs/DEPLOYMENT.md` nginx section: must set `proxy_set_header X-Real-IP $remote_addr;`

---

### Issue #12 / PR #18 — P1 improvements (IMPORTANT)

Four smaller bugs in one PR:

| ID | Bug | Fix |
|---|---|---|
| I2 | Reconcile `skip` without `target_id` stores duplicate | Treat as `skipped`, no insert |
| I3 | Tool cap says 4 in prompt, spec says 2, no enforcement | Counter in `handle_tool_call`, reset in `sync_turn`, prompt says 2 |
| I4 | Profile doc counter resets even when LLM fails | `refresh_profile_doc()` returns `bool`; zero counter only on `True` |
| I6 | `memory_retrieve` omits lifecycle fields | Add `status`, `superseded_by`, `source_message_ids` to JSON |

#### Verify

```bash
pytest tests/test_tools_and_profile.py::test_tool_call_hard_cap -q
```

---

### Issue #13 / PR #19 — Checkpoint message-id tie-break (IMPORTANT)

#### What's wrong

Worker checkpoint is `last_message_created_at` only. Two messages with the **same timestamp** (bulk import, clock ties) can be skipped or reprocessed.

#### The fix

1. **Migration** `schema/13_checkpoint_message_id.sql`:

```sql
ALTER TABLE consolidation_state
  ADD COLUMN IF NOT EXISTS last_message_id UUID NOT NULL
  DEFAULT '00000000-0000-0000-0000-000000000000';
```

2. **`_load_checkpoint`** returns `(datetime, uuid)` tuple

3. **`_fetch_new_turns`** SQL:

```sql
WHERE m.profile_id = $1
  AND (m.created_at > $2 OR (m.created_at = $2 AND m.id > $3::uuid))
  AND m.created_at < $4
```

4. **Advance checkpoint** with last turn's `(created_at, assistant_msg_id)`

5. **Unit test** `test_fetch_cursor_tiebreak` in `test_consolidate_unit.py`

#### Definition of done

- [ ] Two messages same `created_at` — both processed in order
- [ ] Crash mid-batch does not skip messages on restart

---

## 6. After all PRs merge

1. **Re-run Phase 0 harness** against live SAGE (see `docs/napmem/phase0_baseline.md`)
2. **RUNBOOK Step 3** — extraction spike on real dual-write data
3. **RUNBOOK Step 4** — enable worker: `python -m sage_consolidate --once` then systemd timer
4. **Do not set** `SAGE_TOOL_TIER=full` until PR #18 is merged and tested

Verification checklist:

```bash
python tests/run_all_gates.py --require-live
PYTHONPATH=src pytest tests/test_hybrid_search.py tests/test_consolidate_unit.py \
  tests/test_sync_turn.py tests/test_tools_and_profile.py -q
python scripts/verify_hermes_memory_contract.py
```

---

## 7. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `column facts.status does not exist` | Migrations 09–11 not applied | Merge PR #14; run deploy_schema |
| `permission denied for table profiles` in worker | PR #15 not merged | Apply `12_worker_helpers.sql` |
| Duplicate conversations in SQL | PR #16 not merged | Deploy server + reinstall client provider |
| CI NapMem tests skip/fail | Schema not in CI deploy | PR #14 |
| `gate_01` fails on `topic_tracks` | Old DB without 11 | Re-run deploy_schema |
| Auth works but random 429 for all users | Rate limit IP bug | Merge PR #17; check nginx headers |
| Third tool call succeeds | PR #18 not merged | Check `handle_tool_call` counter |

### Windows notes

- Use `;` not `&&` in PowerShell
- Use `$env:PYTHONPATH = "src"` not `PYTHONPATH=src`
- `findstr` instead of `grep` for quick checks

---

## 8. Related documents

| Document | When to read |
|---|---|
| [`JUNIOR_DEV_TASKS.md`](JUNIOR_DEV_TASKS.md) | Quick task checklist with PR links |
| [`FIX_PLAN.md`](FIX_PLAN.md) | Formal verify/fix/done/test per ID |
| [`ADVERSARIAL_REVIEW.md`](ADVERSARIAL_REVIEW.md) | Full audit findings |
| [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md) | Security sign-off criteria |
| [`RUNBOOK.md`](RUNBOOK.md) | Production rollout after fixes merge |

**Questions?** Open a GitHub issue and tag the NapMem label. Link the issue number in your PR description.
