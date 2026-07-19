# Phase 3 — Topic Tracks + Profile Doc (the upper pyramid)

**Goal:** derive the two upper memory layers from the Phase 2 record stream: **topic tracks** (medium-range narratives around recurring topics) and a single **profile doc** (stable global summary). Inject the profile doc into every agent's prompt — it's the cheapest, highest-leverage personalization: constant-size context, no retrieval needed.
**Files touched:** `src/sage_consolidate.py` (extend), `src/sage_mcp_server.py` (3 small endpoints), `client/hermes/memory_provider/__init__.py` (prefetch prepend), new `schema/11_tracks.sql`.
**Depends on:** Phase 2 (records and the worker must exist).

---

## Why these layers (the paper's evidence)

NapMem's ablation: removing the upper levels dropped average accuracy from 62.7 to 54.1. Their success case shows why — when record-level search returned noise for "what state did Nate visit?", the topic track's narrative had the answer. Records are atomic; the connective tissue between them across sessions lives at the track level. The profile doc is the global floor: even with zero retrieval hits, the agent knows who it's talking to.

For SAGE specifically: multiple agents share the store. A profile doc gives every agent — including one that has never talked to you — the same baseline understanding, for the price of ~2 KB of prompt.

---

## Task 3.1 — Schema migration `schema/11_tracks.sql`

```sql
-- 11_tracks.sql
-- Topic tracks + profile doc (Phase 3, NapMem restructure).

CREATE TABLE IF NOT EXISTS topic_tracks (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    title TEXT NOT NULL,                       -- short, unique-ish per profile ("OpenScan trays", "GRC pipeline")
    summary TEXT NOT NULL DEFAULT '',          -- 1-3 sentences; what prefetch/tools list
    narrative TEXT NOT NULL DEFAULT '',        -- the full evolving story; <= 4000 chars enforced in worker
    record_ids UUID[] NOT NULL DEFAULT '{}',   -- provenance: supporting facts (downward pyramid link)
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'merged')),
    merged_into UUID NULL REFERENCES topic_tracks(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_tracks_profile ON topic_tracks(profile_id, status);

ALTER TABLE topic_tracks ENABLE ROW LEVEL SECURITY;
ALTER TABLE topic_tracks FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS topic_tracks_rls ON topic_tracks;
CREATE POLICY topic_tracks_rls ON topic_tracks FOR ALL
    USING (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID)
    WITH CHECK (profile_id = NULLIF(current_setting('app.current_profile_id', true), '')::UUID);

-- Profile doc lives on the tenant row itself: one per profile, by definition.
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS profile_doc TEXT NOT NULL DEFAULT '';
ALTER TABLE profiles ADD COLUMN IF NOT EXISTS profile_doc_updated_at TIMESTAMPTZ NULL;
```

Design notes:
- Tracks mirror the facts lifecycle (`status`/`merged_into`) — same never-delete rule, same reversibility.
- The paper caps tracks at 20 per user. We enforce that in the worker (Task 3.2), not the DB — a DB-level cap would need a trigger; not worth it. `# ponytail: cap enforced in worker; move to DB trigger only if a second writer ever appears.`
- Check whether `profiles` has RLS FORCEd (read `schema/01_profiles.sql`); the two new columns inherit whatever the table already does. The worker updates them under the profile's RLS context like everything else.

---

## Task 3.2 — Worker: `update_topic_tracks(...)`

### Trigger (in `consolidate_profile_once`, after the batch loop)
Run when `consolidation_state.records_since_topic_update >= 20` (paper's threshold) — the counter Phase 2 already increments. Reset it to 0 in the same transaction as the track updates.

### Function outline

```python
async def update_topic_tracks(conn, llm, profile_id) -> dict:
    """One LLM-driven editing round over the profile's topic tracks."""
```
1. **Gather inputs:**
   - Active tracks: `SELECT id, title, summary FROM topic_tracks WHERE profile_id=$1 AND status='active'` (titles + summaries only — the LLM doesn't need full narratives to route records).
   - Unassigned recent records: active facts created since the last topic checkpoint (`consolidation_state.updated_at` works as the marker; simpler: facts whose id is not in any track's `record_ids` — expensive; use the timestamp).
2. **One `chat_json` call** with `TOPIC_SYSTEM` prompt:
   - "You maintain topic tracks: evolving narratives about recurring topics in a user's life/work."
   - Given: existing tracks (id/title/summary), new records (id/type/text).
   - Return a list of operations: `{"ops": [{"op": "assign", "track_id": "...", "record_ids": [...]}, {"op": "create", "title": "...", "summary": "...", "narrative": "...", "record_ids": [...]}, {"op": "revise", "track_id": "...", "summary": "...", "narrative": "..."}, {"op": "merge", "from_track_id": "...", "into_track_id": "..."}]}`
   - Constraints in the prompt: ≤ 20 active tracks (merge or decline to create beyond that); narratives ≤ 4000 chars; a record may go to at most one track; leave records unassigned if no track fits and they don't warrant a new one.
3. **Validate and apply each op in code** (single transaction):
   - `assign` → `UPDATE topic_tracks SET record_ids = record_ids || $new, updated_at = NOW() ...` (dedupe the array in Python first).
   - `create` → reject if active count ≥ 20 (log; skip op). Insert.
   - `revise` → length-check narrative (≤ 4000 chars; else truncate at last sentence boundary and log); update.
   - `merge` → union `record_ids` into target; set source `status='merged', merged_into=target`.
   - Any op referencing an unknown id → skip that op, log, continue. **Never abort the round for one bad op.**
4. **Return stats** `{"assigned": n, "created": n, "revised": n, "merged": n, "skipped_ops": n}`.

Failure containment: if `chat_json` raises `LlmError`, log and return — records stay unassigned and the counter stays high, so the next cycle retries. No partial state (single transaction).

---

## Task 3.3 — Worker: `refresh_profile_doc(...)`

### Trigger
`records_since_profile_update >= 50` (paper's threshold), checked after track updates. Reset counter transactionally with the write.

### Function outline

```python
PROFILE_DOC_BUDGET = 2000   # chars; this goes into EVERY prompt of EVERY agent — keep it small

async def refresh_profile_doc(conn, llm, profile_id) -> None:
```
1. Inputs: current `profile_doc`, all active track titles+summaries, the last ~30 `preference`/`instruction`/`fact` records (these types shape a profile; `event`s mostly don't).
2. One `chat_json` call with `PROFILE_SYSTEM`:
   - "Revise the user profile document. It is injected into every agent's system prompt, so include only stable, broadly useful information: who the user is, durable preferences, standing instructions, active long-term projects."
   - Hard budget stated in prompt: ≤ 2000 chars. Explicit exclusions: session-specific details, one-off events, anything speculative.
   - Output: `{"profile_doc": "..."}`.
3. Validation: non-empty, ≤ `PROFILE_DOC_BUDGET` chars (else truncate at sentence boundary + log), run through the PII guard (same call as facts — the doc travels to every agent). On `LlmError` or empty output: **keep the old doc** (`UPDATE` skipped). The paper does exactly this — failed profile update restores the previous profile.
4. `UPDATE profiles SET profile_doc=$1, profile_doc_updated_at=NOW() WHERE id=$2`.

---

## Task 3.4 — Server: three read endpoints

Add to `src/sage_mcp_server.py`, following the exact house pattern of `memory_retrieve` (authenticate → rate-limit → `db_transaction` → fetch → shape response). All GET, all read-only:

1. **`GET /api/v1/profile/doc`** → `{"profile_doc": str, "updated_at": ts|null}`. Reads the caller's own profile row (RLS scopes it).
2. **`GET /api/v1/topics`** → `{"topics": [{"id", "title", "summary", "updated_at"}]}` — active tracks only, ordered by `updated_at DESC`. Summaries only; this is the cheap listing.
3. **`GET /api/v1/topics/{topic_id}`** → full row incl. `narrative` and `record_ids`. `parse_uuid` the path param exactly like `memory_retrieve` does; 404 on missing/other-tenant (RLS makes other-tenant look missing — that's correct).

No new request models needed (GETs). Add the three routes to whatever route-inventory test exists (grep tests for route lists, e.g. `tests/test_server_security.py` auth coverage — **every new endpoint must appear in the auth-required test list**; this repo clearly cares about that and a reviewer will check).

---

## Task 3.5 — Client: prepend the profile doc in `prefetch`

In `SagePostgresMemoryProvider`:
1. New attrs: `self._profile_doc: str = ""`, `self._profile_doc_fetched_at: float = 0.0`; constant `PROFILE_DOC_TTL_S = 600`.
2. New helper `_get_profile_doc() -> str`: if cache age < TTL return cached; else `GET /api/v1/profile/doc`, cache, return. Exceptions → return last cached value (possibly `""`). One extra HTTP call every 10 minutes, amortized to ~zero.
3. In `prefetch`, before the memory-context block: if doc is non-empty, prepend `"## User Profile\n" + doc + "\n\n"`. The profile block does NOT count against `PREFETCH_TOTAL_BUDGET` (it's capped at 2000 chars server-side and is the highest-value context we have).
4. Update `system_prompt_block` to mention both: "A user profile and relevant memory facts are injected automatically each turn."

---

## Tests

- `tests/test_topic_tracks.py`: op validation (bad id skipped, cap-20 enforced, narrative truncation), merge lifecycle, RLS isolation on `topic_tracks` (copy the gate_02 pattern).
- `tests/test_profile_doc.py`: failed LLM → old doc kept; budget enforcement; endpoint auth (extend the security test list).
- Provider tests: TTL cache behavior; prefetch output contains profile block before memory block.

## Acceptance
- After ~50 records accumulate in a dev profile, worker produces: ≥1 sensible topic track, a non-empty profile doc under 2000 chars.
- `prefetch` output shows profile block + full-text facts, total ≤ ~6.2 KB worst case.
- p95 `prefetch` latency unchanged (the doc fetch is cached; measure with Phase 5 harness).

## Rollback
Disable the two trigger blocks in the worker (or revert the worker file to Phase 2 state); revert the client prepend. Tables/columns sit inert.
