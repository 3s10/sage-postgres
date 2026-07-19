# PRD: NapMem Plan Improvements

**Status:** Draft — amendments to `PRD.md` / `PLAN.md` and phase specs
**Author:** Cursor (review of NapMem-lite plan), 2026-07-19
**Applies to:** `docs/napmem/` @ sage-postgres `9f78ed1` and later
**Parent:** [PRD.md](./PRD.md) — read that first for goals and scope

This document captures recommended changes to the NapMem-lite implementation plan so the project is **demonstrably** better (measurable from day one), more efficient (fewer LLM/HTTP calls), more accurate (retrieval and extraction), and more robust (no silent failures or retrieval cliffs during rollout).

Each section states **problem → change → how we prove it worked**.

---

## 1. Add Phase 0 — Measure & de-risk

### Problem

Phase 5 Step 1 (“capture baseline first”) lives inside the verification phase. It is easy to skip in practice. Without a before-picture, claims of “+15% hit@5” and “no latency regression” are not defensible.

Phase 4 depends on Hermes `MemoryProvider` tool callbacks — assumption #3 in `PRD.md` — but verification is deferred to Phase 4 Task 4.1.

### Change

Insert **Phase 0 — Measure & de-risk** (1–2 days) before Phase 1 merges:

| Step | Deliverable | Pass condition |
|---|---|---|
| 0.1 | Extend `scripts/bench_memory.py` to measure full HTTP `prefetch` path (client embed + `/memory/search` + format), not only raw SQL | p50/p95 recorded in `docs/napmem/baseline.md` |
| 0.2 | Create `scripts/golden_queries.jsonl` + `scripts/eval_retrieval.py`; run against **untouched** system | Baseline hit@5, precision@5, MRR, empty-correct rate recorded |
| 0.3 | Create `scripts/report_storage.sql`; snapshot fact composition and table sizes | Baseline bytes/turn and fact_type breakdown recorded |
| 0.4 | Verify Hermes `MemoryProvider` tool schema + dispatch contract (move Phase 4 Task 4.1 here) | Written pass/fail note in `docs/napmem/baseline.md`; block Phase 4 if fail |
| 0.5 | Extraction spike: run proposed extraction prompt on 50 real turns; human score 1–5 | ≥85% of outputs score ≥4 before Phase 2b worker goes fleet-wide |

Renumber existing phases 1–5 unchanged. Phase 5 becomes “compare against Phase 0 artifacts” only.

### Proof

Every later phase appends to `docs/napmem/results.md` against frozen Phase 0 numbers.

---

## 2. Fix spec bugs (accuracy + robustness)

These are gaps that will cause silent failures if not patched in phase specs before implementation.

### 2.1 Conversation upsert must set `hermes_session_id`

**Problem:** Phase 2 Task 2.2 stores `hermes_session_id` in conversation **metadata**, but `conversations.hermes_session_id` is the column used for session scoping (`UNIQUE(hermes_session_id, profile_id)`). `CreateConversationRequest` does not expose that field today. Restarts can create duplicate conversations; `memory_context` session scoping breaks.

**Change:**

- Add `hermes_session_id: str | None` to `CreateConversationRequest`, persisted to the column (not only metadata).
- Add `POST /api/v1/conversations/ensure` (or equivalent upsert): given `hermes_session_id`, return existing conversation id or create one.
- Client `_ensure_conversation(session_id)` calls ensure/upsert, not blind create.

**Proof:** Test — two provider restarts with same `session_id` → one conversation row; `memory_context` with `conversation_id` returns same session’s messages.

### 2.2 Extraction type `"fact"` must map to schema `fact_type`

**Problem:** Worker extraction prompt outputs types `{fact, event, preference, instruction}`. `schema/10_records.sql` adds `event`, `preference`, `instruction` to the CHECK constraint but not `'fact'`. Storing extraction type `"fact"` as-is will 422.

**Change:** Document and enforce mapping in `src/sage_consolidate.py`:

| Extraction `type` | Stored `fact_type` |
|---|---|
| `fact` | `concept` |
| `event` | `event` |
| `preference` | `preference` |
| `instruction` | `instruction` |

Validate in `_store_record`; reject unknown types before INSERT.

**Proof:** Unit test — all four extraction types persist without 422; golden set includes event vs preference disambiguation queries.

### 2.3 `text_hash` UNIQUE vs reconciliation

**Problem:** `facts` has `UNIQUE(profile_id, text_hash)`. Updates and merges change text; the plan does not require hash recomputation. Inserts after merge/update can violate uniqueness.

**Change:**

- `_store_record` always sets `text_hash = sha256(normalized_text)`.
- `update` / `merge` always **insert a new row** and supersede the old one (never UPDATE `text` in place).
- Spec this explicitly in `phase2_records.md` Task 2.4.

**Proof:** Test — merge two facts → two rows, old row `status='superseded'`, new row has fresh hash, no unique violation.

### 2.4 Checkpoint must not use timestamp alone

**Problem:** `consolidation_state.last_message_created_at` can skip or duplicate messages under concurrent appends or identical timestamps.

**Change:**

- Checkpoint on `(last_message_created_at, last_message_id)` or monotonic `sequence_number` per conversation.
- Worker query: `WHERE (created_at, id) > (checkpoint_ts, checkpoint_id)`.

**Proof:** Test — two messages same millisecond → both processed exactly once; restart mid-batch → no duplicates.

---

## 3. Split Phase 2 — avoid retrieval cliff

### Problem

Phase 2 deletes raw `agent_memory` writes immediately, but typed facts appear only after the worker runs (minutes later). During that window retrieval gets **worse**, not better.

### Change

| Sub-phase | Behavior | Flag |
|---|---|---|
| **2a** | `sync_turn` writes episodic messages; **keep** existing `agent_memory` fact write (dual-write) | `SAGE_LEGACY_TURN_FACTS=on` (default) |
| **2b** | Worker live on one profile; validate extraction quality for ≥1 week | worker cron/systemd |
| **2c** | Stop `agent_memory` writes; default search excludes legacy blobs | `SAGE_LEGACY_TURN_FACTS=off`, `SAGE_EXCLUDE_LEGACY=on` |

Add server-side `exclude_fact_types: list[FactType]` on `SearchRequest` (default empty until 2c, then default `["agent_memory"]` when flag on).

### Proof

| Check | After 2a | After 2c |
|---|---|---|
| Episodic messages per turn | 2 | 2 |
| New `agent_memory` facts/week | >0 | 0 |
| Typed facts with provenance | growing | 100% of new extractions |
| hit@5 vs Phase 0 baseline | no regression | ≥ baseline + target |

---

## 4. Retrieval accuracy (beyond truncation fix)

Phase 1 fixes the 200-character bug — necessary but not sufficient.

### 4.1 Switch `prefetch` to `/memory/context`

**Problem:** `prefetch` calls `/memory/search` only. `/memory/context` already returns ranked facts **and** recent session messages. Queries like “what did we just decide?” fail when vector search over old blobs cannot see the current turn.

**Change (Phase 1 or early Phase 2):**

- `prefetch` POSTs to `/memory/context` with `conversation_id` from `_ensure_conversation(session_id)`.
- Format two blocks: `## Recent conversation` (messages) then `## Long-term memory` (facts), both under existing char budgets.

**Proof:** Golden set “recency” category — hit@5 improves vs vector-only prefetch; measure before/after in Phase 0/5 harness.

### 4.2 Similarity threshold in prefetch

**Problem:** Prefetch injects top-5 facts regardless of relevance distance.

**Change:** Drop facts below `SIMILARITY_FLOOR` (0.55, same as reconciliation). Server already computes `_similarity_score` in `memory_context`.

**Proof:** Report precision@5 and empty-correct rate on golden set; fewer poisoned prompts in manual review.

### 4.3 Hybrid search on both endpoints

**Problem:** Phase 1 spec updates `memory_search` only. `memory_context` has its own vector query — behavior diverges if only one path gets FTS+RRF.

**Change:** Apply identical hybrid RRF logic to both `memory_search` and `memory_context` fact queries behind `SAGE_HYBRID_SEARCH`.

**Proof:** Same query via both endpoints returns same fact ordering (modulo message block in context).

### 4.4 Exclude legacy turn blobs once worker is live

**Problem:** Old `agent_memory` turn blobs are near-duplicates that crowd top-k after typed facts exist.

**Change:** When `SAGE_EXCLUDE_LEGACY=on`, default `exclude_fact_types=['agent_memory']` on search/context unless caller overrides.

**Proof:** `report_storage.sql` shows zero new `agent_memory` rows/week; golden set precision@5 improves after 2c.

---

## 5. Worker efficiency (same quality, fewer calls)

No new services or dependencies.

| Optimization | Where | Expected savings |
|---|---|---|
| `text_hash` match → skip before embed | `_store_record` | Skip embed + INSERT on exact duplicate |
| `text_hash` match → skip before reconcile LLM | `reconcile_record` | Skip LLM when active fact has same hash |
| Idempotent extraction key | worker | `(profile_id, sorted(source_message_ids), text)` — skip if exists |
| Batch message append | `POST .../messages/batch` | 2 HTTP calls/turn → 1 |
| Profile doc before topic tracks | Phase 3 reorder | One high-ROI LLM call before expensive topic summarization |
| Feedback boost in ranking | `memory_search` / RRF | +rank for facts with positive `feedback` rows (table already exists) |

### Phase 3 reorder

Build **profile doc** (Task 3.3, 3.5) before **topic tracks** (Tasks 3.1–3.2). Profile doc is capped, always injected, and cheap; topic tracks need stable typed facts and are noisier early.

**Proof:** Worker LLM calls/profile/cycle count logged; target ≤ prior plan estimate after optimizations.

---

## 6. Verification — make “better” provable

### 6.1 Golden query set categories

Minimum ~30 queries:

| Category | Tests |
|---|---|
| Exact string | Names, IDs, paths → hybrid FTS |
| Paraphrase | Semantic recall → vector |
| Negative | Unmentioned facts → empty prefetch correct |
| Event vs preference | “salsa fundraiser” vs “loves salsa” → extraction taxonomy |
| Recency | “last turn” → episodic/context path |

Report **hit@5, precision@5, MRR, empty-correct rate** separately (not one blended score).

### 6.2 Composition SQL gates (append after each phase)

```sql
-- After Phase 2c: no new turn blobs
SELECT count(*) FROM facts
 WHERE fact_type = 'agent_memory'
   AND created_at > NOW() - INTERVAL '7 days';

-- After Phase 2b: provenance on new extractions
SELECT count(*) FROM facts
 WHERE cardinality(source_message_ids) = 0
   AND fact_type NOT IN ('agent_memory', 'document', 'concept')
   AND created_at > NOW() - INTERVAL '7 days';
```

Pass: first query = 0 after 2c; second query = 0 for new worker output.

### 6.3 Extraction quality gate (before fleet rollout)

Human review of first 100 worker outputs, scored 1–5 on: correct type, not over-generalized, provenance correct.

**Pass threshold:** ≥85% score ≥4. Blocks `SAGE_LEGACY_TURN_FACTS=off` fleet-wide until pass.

---

## 7. Phase 4 — tool safety upgrade

Existing opt-in gating (`SAGE_TOOL_TIER=off` default) is correct. Add:

**Hard cap:** max **2 memory tool calls per agent turn**, enforced in client dispatch (not prompt-only). Paper’s untrained-model failure included call spam (3.97 vs 2.15 avg calls).

Move Hermes contract verification to **Phase 0** (§1 step 0.4); Phase 4 Task 4.1 becomes “confirm Phase 0 pass still holds.”

**Proof:** Phase 4 acceptance — tool-enabled agent on 10 no-memory-needed tasks: ≤2 total tool calls, passive agents byte-identical to tier=off.

---

## 8. Non-goals (unchanged — do not expand scope)

- No new services, queues, Celery, Kafka
- No RL training or agent write/delete memory tools
- No graph-store integration for topic tracks
- No embedding model migration (MiniLM-384 stays; separate project)
- No server-side embedding in Phase 1 (client embed remains local/fast)

---

## 9. Updated phase overview

| Phase | Name | Est. | Notes |
|---|---|---|---|
| **0** | Measure & de-risk | 1–2 days | **New.** Baseline, golden set, Hermes contract, extraction spike |
| 1 | Retrieval quick wins | 1–2 days | + context path, threshold, hybrid on both endpoints |
| 2a | Episodic dual-write | 1 day | Messages + legacy facts |
| 2b | Worker + typed facts | 4–6 days | Unchanged core; bug fixes from §2 |
| 2c | Retire turn blobs | 0.5 day | Flags + exclude legacy from search |
| 3 | Profile doc, then topic tracks | 2–3 days | Reordered |
| 4 | Opt-in navigation | 1–2 days | + per-turn call cap |
| 5 | Verify vs Phase 0 | 1–2 days | Compare only; no “capture baseline” here |

**Total:** ~12–18 days junior dev (vs ~10–15 in original plan) — extra time buys measurable proof and avoids rollout cliff.

---

## 10. Success metrics (additions to PRD §4)

| Metric | Baseline (Phase 0) | Target |
|---|---|---|
| precision@5 on golden set | TBD | +10% relative vs hit@5 target |
| empty-correct rate (negative queries) | TBD | ≥90% |
| New `agent_memory` facts/week after 2c | TBD | 0 |
| Worker extraction quality (human score ≥4) | n/a | ≥85% of first 100 |
| Memory tool calls on no-memory tasks (Phase 4) | n/a | ≤2 per turn |

---

## 11. Highest-leverage five (if scope must shrink)

1. **Phase 0** — baseline + golden set + extraction spike
2. **Conversation upsert** — `hermes_session_id` column + ensure endpoint
3. **Phase 2 split** — dual-write until worker quality proven
4. **`prefetch` → `memory_context`** + similarity threshold + exclude legacy blobs
5. **Fact-type mapping + text_hash** — prevent 422s and unique violations

---

## 12. Document map (updated)

| File | Contents |
|---|---|
| `PRD.md` | Original NapMem-lite goals and scope |
| **`PRD-IMPROVEMENTS.md`** | **This document — plan amendments** |
| `PLAN.md` | Phase ordering (update to include Phase 0 and 2a/2b/2c) |
| `phase1_retrieval.md` | Truncation, hybrid search, context prefetch |
| `phase2_records.md` | Episodic writes, worker, provenance (apply §2 bug fixes) |
| `phase3_consolidation.md` | Profile doc before topic tracks |
| `phase4_navigation.md` | Opt-in tools + call cap |
| `phase5_verification.md` | Compare against Phase 0 baseline |
