# Phase 2 — Typed Records, Reconciliation, Provenance

**Goal:** stop dumping raw turns into the fact store as the only memory path. Live turns flow into the episodic store; a background worker extracts compact **typed** facts with **provenance** and **reconciliation**.

**Split into three sub-phases** to avoid a retrieval cliff:

| Sub-phase | `sync_turn` behavior | Search default |
|---|---|---|
| **2a** | Episodic messages + legacy `agent_memory` fact (dual-write) | unchanged |
| **2b** | Episodic only; worker produces typed facts | unchanged |
| **2c** | Episodic only; stop turn blobs | exclude `agent_memory` when `SAGE_EXCLUDE_LEGACY=on` |

**Flags:** `SAGE_LEGACY_TURN_FACTS=on|off` (client, default **`off`** — Phase 2c). `SAGE_EXCLUDE_LEGACY=on|off` (server, default **`on`**).

**Spec bug fixes (required in 2b):**
- **Conversation upsert:** `POST /api/v1/conversations/ensure` sets `hermes_session_id` column (not metadata only). **Status @ `bc3c2d5`: not implemented** — client uses blind `POST /conversations`; see `ADVERSARIAL_REVIEW.md` C3 / `FIX_PLAN.md` F-C3.
- **Extraction type mapping:** LLM `fact` → stored `concept`; `event`/`preference`/`instruction` as-is. **Status:** worker stores LLM type `fact` directly (valid after `10_records.sql` widened CHECK); mapping to `concept` deferred unless legacy search filters require it.
- **`text_hash`:** recompute on every insert; update/merge always insert new row + supersede (never UPDATE text in place). **Status:** implemented in worker.
- **Checkpoint:** `(last_message_created_at, last_message_id)` tuple, not timestamp alone. **Status:** timestamp-only — see `FIX_PLAN.md` F-I1.

**Files touched:** `client/hermes/memory_provider/__init__.py`, `src/sage_types.py`, `src/sage_mcp_server.py`, new `schema/10_records.sql`, new `src/sage_consolidate.py`, new `src/sage_llm.py`, tests.

**Depends on:** Phase 0 complete; composes with Phase 1 but does not require it.

**This is the core phase.** Everything in Phases 3–4 builds on 2b.

---

## The shape of the change (read this before any task)

Today:
```
agent turn ──sync_turn──> POST /memory/store  (raw 2-message blob becomes a "fact")
```

After Phase 2a (dual-write):
```
agent turn ──sync_turn──> POST /conversations/{id}/messages (x2)
                     └──> POST /memory/store (agent_memory)   [until 2c]
                                        │
                    (background, Phase 2b+)
                                        ▼
                          src/sage_consolidate.py worker
                          ...
```

After Phase 2c: remove the `/memory/store` branch; default search excludes `agent_memory`.

Why a background worker and not inline extraction in `sync_turn`?
- Extraction is an LLM call (seconds). `sync_turn` runs in the agent's turn loop; it must stay at "one HTTP POST" cheap.
- Batching turns (the paper uses batches of ~5) gives the extractor context and cuts LLM calls 5×.
- A worker can crash, restart, and resume from its checkpoint without losing anything, because the raw messages are durably stored first.

---

## Task 2.1 — Schema migration `schema/10_records.sql`

### Why each piece exists
- **New fact types** `event`, `preference`, `instruction`: the paper's four-type taxonomy (we already have `fact`-like types). The `event` vs `preference` split is load-bearing — it's the guard against the paper's documented failure mode (one salsa fundraiser ≠ "user loves salsa").
- **`source_message_ids UUID[]`**: provenance. Which messages support this fact.
- **`status` + `superseded_by`**: reconciliation must never destroy information. An `update`d fact is *superseded*, not deleted — the old row stays, points at its replacement, and drops out of retrieval via a `status = 'active'` filter.
- **`consolidation_state` table**: the worker's checkpoint. One row per profile.

### Full file

```sql
-- 10_records.sql
-- Typed memory records + provenance + worker checkpoint (Phase 2, NapMem restructure).

-- 1. Widen the fact_type CHECK. Keep every existing value; add the three new ones.
--    NOTE: read the current constraint name first:
--      SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint
--      WHERE conrelid = 'facts'::regclass AND contype = 'c';
--    and replace facts_fact_type_check below if it differs.
ALTER TABLE facts DROP CONSTRAINT IF EXISTS facts_fact_type_check;
ALTER TABLE facts ADD CONSTRAINT facts_fact_type_check CHECK (fact_type IN (
    'agent_memory', 'user_profile', 'evidence', 'concept', 'document',
    'event', 'preference', 'instruction'
));

-- 2. Provenance + reconciliation lifecycle.
ALTER TABLE facts ADD COLUMN IF NOT EXISTS source_message_ids UUID[] NOT NULL DEFAULT '{}';
ALTER TABLE facts ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'active'
    CHECK (status IN ('active', 'superseded'));
ALTER TABLE facts ADD COLUMN IF NOT EXISTS superseded_by UUID NULL REFERENCES facts(id);

CREATE INDEX IF NOT EXISTS idx_facts_status ON facts(profile_id, status);

-- 3. Worker checkpoint: monotonic (created_at, message_id) per profile.
CREATE TABLE IF NOT EXISTS consolidation_state (
    profile_id UUID PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE,
    last_message_created_at TIMESTAMPTZ NOT NULL DEFAULT 'epoch',
    last_message_id UUID NULL,
    records_since_topic_update INT NOT NULL DEFAULT 0,   -- used by Phase 3
    records_since_profile_update INT NOT NULL DEFAULT 0, -- used by Phase 3
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE consolidation_state ENABLE ROW LEVEL SECURITY;
ALTER TABLE consolidation_state FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS consolidation_state_rls ON consolidation_state;
CREATE POLICY consolidation_state_rls ON consolidation_state FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);
```

Also update `src/sage_types.py::FactType` — add `EVENT`, `PREFERENCE`, `INSTRUCTION`. Map extraction type `fact` → store as `concept` in `_store_record`.

### Retrieval must respect `status`
Grep `src/sage_mcp_server.py` for every `FROM facts` query (`memory_search`, `memory_context`, `memory_retrieve`) and add `WHERE f.status = 'active'` (or `AND f.status = 'active'`). **Exception:** `memory_retrieve` (fetch by id) should return superseded facts too, but include `status` and `superseded_by` in its response — that's the provenance-inspection path.

### Tests
- `tests/gate_01_schema_verify.py` pattern: new columns/table exist, CHECK accepts `'preference'`, rejects `'bogus'`.
- RLS test for `consolidation_state` following `tests/gate_02_rls_isolation.py`.

---

## Task 2.2 — Client: `sync_turn` writes to the episodic store

### Where
`client/hermes/memory_provider/__init__.py`.

### What
Replace the body of `sync_turn` and add one helper + one instance attribute.

```python
# __init__ gains:
self._conversation_id: str | None = None

def _ensure_conversation(self, session_id: str) -> str | None:
```
Block-by-block:
1. If `self._conversation_id` is set, return it (one conversation per provider lifetime/session).
2. POST `/api/v1/conversations/ensure` with `{"hermes_session_id": session_id, "title": ..., "source": self._agent_id}` — upserts by session id (see Phase 2 spec bug fix; do not blind-create duplicates).
3. Cache and return `data["conversation_id"]` (read `create_conversation` in the server to confirm the response key — verify, don't guess).
4. On any exception: `logger.debug`, return `None`. Caller treats `None` as "skip this turn's sync"; next turn retries. A dropped turn is acceptable; a crashed agent turn is not.

```python
def sync_turn(self, user_content: str, assistant_content: str, *, session_id: str = "") -> None:
```
1. Guard: `self._cfg` falsy → return.
2. `conv_id = self._ensure_conversation(session_id)`; `None` → return.
3. POST `/api/v1/conversations/{conv_id}/messages` twice, wrapped in one try/except:
   - `{"role": "user", "content": user_content}`
   - `{"role": "assistant", "content": assistant_content}`
4. **Phase 2a:** keep legacy fact-store call until 2c. **Phase 2c:** delete the `/memory/store` branch.
5. Exceptions: `logger.debug`, return. Same never-break-a-turn rule as everywhere else in this file.

Notes:
- `AppendMessageRequest` caps content at 1 MB; no client-side truncation needed.
- The server PII guard (`guard_sensitive_text`) runs on append — a PII rejection will surface as an HTTP error; it's caught and logged like any other failure (this matches how `sync_turn` failures behave today).

### Tests
Extend the provider tests (mock `_request`): `sync_turn` issues create-conversation once then two message appends; conversation id is cached across calls; failure of create → no message appends, no exception.

---

## Task 2.3 — LLM client: `src/sage_llm.py` (new, small)

### Why a separate file
The worker needs chat completions against Lemonade. Keep it minimal and dependency-free so the worker stays testable (tests inject a fake).

### Outline

```python
"""Minimal OpenAI-compatible chat client for local LLM (Lemonade).

Env:
  SAGE_LLM_URL    e.g. http://127.0.0.1:8000/v1/chat/completions  (required by worker)
  SAGE_LLM_MODEL  model name passed through (required by worker)
  SAGE_LLM_TIMEOUT_S  default 120
"""

class LlmError(Exception): ...

def chat_json(system: str, user: str, *, max_tokens: int = 2048) -> dict:
```
Block-by-block for `chat_json`:
1. Build payload: `{"model": ..., "messages": [{"role":"system",...},{"role":"user",...}], "temperature": 0.1, "max_tokens": max_tokens, "response_format": {"type": "json_object"}}`. Low temperature: extraction is a transcription task, not a creative one. If Lemonade rejects `response_format`, drop that key (try once with, retry once without).
2. POST with `urllib.request` (stdlib — check `pyproject.toml` first; if `httpx` is already a runtime dep, use it instead. Do NOT add a dependency for this).
3. Extract `choices[0].message.content`; strip Markdown code fences if present (` ```json ... ``` ` — local models do this constantly); `json.loads`.
4. On JSON parse failure: retry ONCE with an appended user line `"Your previous output was not valid JSON. Output only JSON."` Then raise `LlmError`.
5. Never retry more than once, never loop — the worker's cycle cadence is the retry loop.

### Tests
`tests/test_sage_llm.py` with a stub HTTP server or monkeypatched urlopen: happy path, fence-stripping, single retry then `LlmError`.

---

## Task 2.4 — The consolidation worker: `src/sage_consolidate.py` (new)

This is the heart of the phase. Read `src/hermes_ingest.py` first — you will reuse its `EmbeddingGenerator` (line 84) and its advisory-lock pattern (`_profile_lock_key` / `_acquire_profile_lock`, lines 102–110). Import them; do not copy-paste.

### Module header and constants

```python
"""SAGE consolidation worker (NapMem Phase 2).

Reads new episodic messages per profile, extracts typed memory records via a
local LLM, reconciles them against existing facts, and stores them with
provenance. Designed to run as a cron job (--once) or a simple loop.

Never runs in any request path. Safe to kill at any moment: progress is
checkpointed transactionally with the writes it describes.
"""
TURN_BATCH_SIZE = 5          # paper's steady-state flush size
RECENT_RECORDS_FOR_CONTEXT = 10
SIMILAR_TOP_K = 5            # reconciliation candidate pool
SIMILARITY_FLOOR = 0.55      # below this cosine similarity, skip LLM and just store
MAX_BATCHES_PER_CYCLE = 20   # bound one cycle's work; leftovers picked up next cycle
```

`SIMILARITY_FLOOR` rationale: if nothing in the store is even vaguely similar, reconciliation is a foregone conclusion (`store`) — skip the LLM call. This is the main cost lever; most records in a fresh store take this fast path.

### Function 1: `_load_checkpoint(conn, profile_id) -> datetime`
- `INSERT INTO consolidation_state (profile_id) VALUES ($1) ON CONFLICT DO NOTHING`, then `SELECT last_message_created_at ...`.
- Returns the timestamp. One query pair, no cleverness.

### Function 2: `_fetch_new_turns(conn, profile_id, since) -> list[Turn]`
- Query `messages` joined to `conversations` where `m.profile_id = $1 AND m.created_at > $2 AND m.role IN ('user','assistant')`, ordered by `conversation_id, created_at`, limited to `TURN_BATCH_SIZE * MAX_BATCHES_PER_CYCLE * 2` rows.
- Group into `Turn` dataclass instances: `Turn(user_msg_id, assistant_msg_id, user_text, assistant_text, created_at)` by pairing consecutive user→assistant messages **within the same conversation**. Unpaired trailing user message: leave it for the next cycle (the assistant reply may not be written yet).
- **Do not process a partial batch newer than 2× the interval** — i.e., only consume turns older than ~60s so we never split a mid-flight exchange. Simplest rule: exclude turns whose `created_at` is within 60 seconds of `now()`.

### Function 3: `extract_records(llm, turns, recent_records) -> list[dict]`
- One `chat_json` call per batch of up to `TURN_BATCH_SIZE` turns.
- System prompt (store as module constant `EXTRACTION_SYSTEM`; adapted from the paper's Fig. 7 template):
  - You extract long-term memory records from conversation turns.
  - Types, with one-line definitions each: `fact` (stable world/user fact), `event` (something that happened, time-bound), `preference` (a durable like/dislike/way-of-working — NEVER inferred from a single event), `instruction` (a standing directive to the agent).
  - Each record must be self-contained (readable without the conversation), ≤ 400 chars, and cite the message ids it came from.
  - "If nothing is worth remembering long-term, return an empty list." (Most small talk extracts nothing — that's a feature; it's the dedup half of the storage win.)
  - Output schema: `{"records": [{"type": "...", "text": "...", "source_message_ids": ["..."]}]}`
- User message: the batch of turns, each prefixed with its message ids, plus `recent_records` (last N stored facts, text only) as "already known — do not re-extract" context.
- Validation (code, not trust): drop any record whose `type` isn't one of the four, whose `text` is empty/>1000 chars, or whose `source_message_ids` aren't a subset of the batch's actual message ids. Log what was dropped. Return the survivors.

### Function 4: `reconcile_record(conn, llm, embedder, profile_id, record) -> str`
Returns the action taken: `"stored" | "skipped" | "updated" | "merged"`.
1. `embedding = embedder.generate(record["text"])`.
2. Vector search: top `SIMILAR_TOP_K` **active** facts of the *same fact_type* by cosine (reuse the SQL shape from `memory_context`, plus `status='active' AND fact_type=$type`). Convert distance→similarity via the same formula as `_similarity_score` in the server (import it or mirror it — one source of truth preferred; move it to `sage_types.py` if importing the server module drags in FastAPI).
3. If best similarity < `SIMILARITY_FLOOR` → `_store_record(...)`, return `"stored"` (fast path, no LLM).
4. Else `chat_json` with `RECONCILE_SYSTEM` prompt: show the new record and the ≤5 candidates (id, text, type, timestamps). Ask for one action:
   - `store` — genuinely new information. **Instructed default when unsure.**
   - `skip` — duplicate of candidate X, nothing new.
   - `update` — candidate X is outdated; new record replaces it.
   - `merge` — new record + candidate X are fragments of one fact; provide `merged_text`.
   - Output schema: `{"action": "...", "target_id": "...", "merged_text": "..."}` (fields optional per action).
5. Enforce in code:
   - `skip` → do nothing, return.
   - `update` → insert new fact; `UPDATE facts SET status='superseded', superseded_by=$new WHERE id=$target AND profile_id=$p`.
   - `merge` → insert fact with `merged_text` and `source_message_ids = new ∪ target's`; supersede target.
   - Unknown action / missing target / target not in the candidate list → treat as `store` and log a warning. The LLM proposes; the code disposes.

### Function 5: `_store_record(conn, profile_id, record, embedding) -> uuid`
- Mirrors the server's `memory_store` insert (facts row + `fact_embeddings_384` row) but in-process. Read `memory_store` (line 648) and `_insert_facts_batch` in `hermes_ingest.py` (line 314) — follow whichever insert shape `_insert_facts_batch` uses, since it already handles both tables. Set `source='consolidator'`, `metadata={"extraction_batch": <cycle timestamp>}`, and the new `source_message_ids` column.
- Run content through the same PII guard the server uses (`guard_sensitive_text` from `sage_guard`/`pii_guard` — find its import path and call it identically). The worker must not become a PII-guard bypass.

### Function 6: `consolidate_profile_once(pool, profile_id, llm, embedder) -> dict`
The orchestrator. Returns a stats dict for logging.
1. Acquire connection; `_acquire_profile_lock(conn, profile_id)` (advisory lock — if another worker run holds it, return `{"skipped": "locked"}`; use the try-variant `pg_try_advisory_lock` so overlapping cron runs exit instead of queueing).
2. Set RLS context the same way `db_transaction` does (`SET app.current_profile_id ...`). Reuse `db_transaction` if importable without the FastAPI app side effects; otherwise replicate its two statements.
3. `since = _load_checkpoint(...)`; `turns = _fetch_new_turns(...)`; empty → return.
4. For each batch of `TURN_BATCH_SIZE` turns (max `MAX_BATCHES_PER_CYCLE`):
   - **One transaction per batch**: extract → reconcile each record → advance `last_message_created_at` to the batch's max `created_at` → increment the two `records_since_*` counters (Phase 3 reads them) → commit.
   - Crash mid-batch ⇒ transaction rolls back ⇒ next run redoes the whole batch. Idempotence comes from reconciliation itself: re-extracted duplicates hit `skip`. This is why the checkpoint update MUST be in the same transaction as the inserts.
5. Return stats: `{"turns": n, "extracted": n, "stored": n, "skipped": n, "updated": n, "merged": n}`.

### Function 7: `main()`
- `argparse`: `--once` (single cycle, for cron and for tests), `--profile <uuid>` (limit to one profile, for debugging).
- Load env (`SAGE_DSN` via the server's `_require_dsn` pattern, `SAGE_LLM_URL`, `SAGE_LLM_MODEL`, `SAGE_CONSOLIDATE_INTERVAL` default 300).
- Create pool, embedder, iterate profiles (`SELECT id FROM profiles` — as a superuser-ish role this bypasses RLS; use the same role the ingest script uses), call `consolidate_profile_once` per profile, log the stats dict as one structured line per profile.
- Loop with `asyncio.sleep(interval)` unless `--once`.
- Signal handling: none needed — kill-safe by design (see Function 6).

### Deployment
- Dev: `python -m src.sage_consolidate --once`.
- Prod: schedule `--once` every 5 min (Task Scheduler / systemd timer / cron — match how `start_server.sh` is managed on the host). Document the chosen mechanism in the ops README.

### Tests (`tests/test_consolidate.py`)
Use a fake `chat_json` (inject the function; design the worker to take `llm=chat_json` as a parameter for exactly this reason) and the existing DB fixtures from `tests/conftest.py`:
1. **Turn pairing:** interleaved conversations pair correctly; trailing unpaired user message is deferred.
2. **Extraction validation:** LLM returning a bad type / foreign message id → record dropped, cycle continues.
3. **Fast path:** empty store → no reconcile LLM call (assert fake not called), record stored with provenance ids.
4. **Skip path:** identical record extracted twice → second reconciles to `skip`; fact count unchanged.
5. **Update path:** target superseded, `superseded_by` set, old fact absent from `/memory/search` results, present via `/memory/{id}`.
6. **Checkpoint:** crash simulation (raise after first batch) → rerun processes only remaining batches; no duplicate active facts.
7. **Lock:** second concurrent run returns `{"skipped": "locked"}`.

### Acceptance
- Run two real Hermes sessions against a dev SAGE; run worker `--once`; inspect `facts`: typed, compact, provenance-linked records exist; no new raw turn blobs.
- Kill the worker mid-cycle (test 6 automated + one manual kill); rerun; verify no duplicates.
- All Phase 2 tests + all existing gates green.

---

## Phase 2 rollback
Stop the worker (remove the schedule); revert the client file (turns resume flowing as raw `agent_memory` facts, exactly today's behavior). Extracted facts remain valid and searchable; no cleanup required.
