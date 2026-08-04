# Phase 1 — Retrieval Quick Wins

**Goal:** stop throwing away evidence at the client, and stop missing exact-term matches at the server.
**Files touched:** `client/hermes/memory_provider/__init__.py`, `src/sage_mcp_server.py`, new `schema/09_fts.sql`.
**Depends on:** Phase 0 baseline captured (`phase0_baseline.md`).
**Feature flags:** `SAGE_HYBRID_SEARCH` (server; `on`/`off`, default `off` until acceptance).

**Also in Phase 1 (from plan review):**
- Task 1.3 — `prefetch` uses `/memory/context` with `conversation_id` when available (recency queries).
- Task 1.4 — Drop facts below `SIMILARITY_FLOOR` (0.55) in prefetch formatting.
- Task 1.2 applies hybrid RRF to **both** `memory_search` and `memory_context` fact queries.

---

## Task 1.1 — Fix the 200-character truncation in `prefetch`

### Why
`prefetch` currently truncates every fact to 200 chars (`r['text'][:200]`). A fact like a saved decision or config detail gets cut mid-sentence, and the agent has no way to see the rest. The NapMem paper calls this the "partial evidence" failure of passive retrieval. We can't give the small models navigation tools, so the passive block itself must carry full evidence — under a sane total budget so we don't blow up the prompt either.

### Where
`client/hermes/memory_provider/__init__.py`, method `SagePostgresMemoryProvider.prefetch` (currently lines 118–137).

### What (function outline)

```python
# Module-level constants, next to EMBEDDING_DIM (line ~36):
PREFETCH_TOTAL_BUDGET = 4000   # max total characters injected into the prompt
PREFETCH_FACT_CAP = 1200       # max characters from any single fact

def prefetch(self, query: str, *, session_id: str = "") -> str:
```

Block-by-block:

1. **Guard clause** (unchanged): if `self._cfg` is falsy, return `""`. The provider is not configured; memory silently absent is the designed degradation.
2. **Embed + request** (mostly unchanged): compute `embedding = self._embed(query)`, then POST to `/api/v1/memory/search`. **Change:** include the raw query text in the body — `{"query": query[:4096], "embedding": embedding, "top_k": 5, "return_embeddings": False}`. `SearchRequest.query` already exists server-side (max_length 4096); sending it is what lets Task 1.2's hybrid search work without a second client release.
3. **Empty check** (unchanged): no results → return `""`.
4. **Budgeted formatting** (the fix). Replace the `[:200]` loop with:
   ```python
   lines = ["## SAGE Memory Context\n"]
   remaining = PREFETCH_TOTAL_BUDGET
   for r in results:
       text = r["text"][:PREFETCH_FACT_CAP]
       if len(text) > remaining:
           break            # budget exhausted; drop lower-ranked facts entirely
       lines.append(f"- [{r.get('fact_type','?')}] {text} (src: {r.get('source','unknown')})")
       remaining -= len(text)
   return "\n".join(lines)
   ```
   Design decisions a junior dev should understand:
   - **Whole-fact-or-nothing** beats truncating the last fact: a complete lower-value fact is more useful than half a sentence (that's the bug we're fixing).
   - Results arrive ranked by the server; dropping from the tail loses the least value.
   - The `[fact_type]` prefix costs a few chars and lets the agent weigh evidence ("[preference]" vs "[event]" — see Phase 2 and the paper's over-generalization failure case).
5. **Exception handling** (unchanged): any exception → `logger.debug` + return `""`. Memory must never break a turn.

### Tests
Add `client/hermes/memory_provider/test_prefetch_budget.py` (plain pytest, mock `_request` and `_embed`):
- A fact longer than `PREFETCH_FACT_CAP` is capped at exactly `PREFETCH_FACT_CAP` chars.
- Facts are dropped (not truncated) once the total budget is exhausted.
- Empty result list returns `""`.
- `_request` raising returns `""` (no exception escapes).

### Acceptance
- Injected block never exceeds ~4.1 KB.
- A stored 500-char fact appears in full in the block (was: cut at 200).

---

## Task 1.2 — Hybrid FTS + vector search with RRF

### Why
Cosine over 384-dim MiniLM misses exact identifiers ("RBVM", "PCA9685", "<AGENT-NET-IP>") that keyword search finds trivially. Postgres ships full-text search; combining both with Reciprocal Rank Fusion (RRF) is the same recipe NapMem uses (RRF with k=60). No new dependency, one migration, one endpoint change.

### Where
- New migration `schema/09_fts.sql`.
- `src/sage_mcp_server.py`, function `memory_search` (line 599) — and ONLY that function in this phase. (`memory_context` keeps vector-only; it can adopt hybrid later if Phase 5 shows it matters.)

### Migration `schema/09_fts.sql` (full file)

Follow the house style of `schema/03_semantic.sql` (idempotent `IF NOT EXISTS`, comment header):

```sql
-- 09_fts.sql
-- Full-text search support for hybrid retrieval (Phase 1, NapMem restructure).
-- Generated column: to_tsvector with an explicit config is IMMUTABLE, which is
-- what makes GENERATED ALWAYS legal here. 'english' matches the corpus language.

ALTER TABLE facts
    ADD COLUMN IF NOT EXISTS text_tsv tsvector
    GENERATED ALWAYS AS (to_tsvector('english', left(text, 65536))) STORED;

CREATE INDEX IF NOT EXISTS idx_facts_tsv ON facts USING GIN (text_tsv);
```

Notes for the implementer:
- `left(text, 65536)` guards against pathological inputs; `StoreRequest.text` is already capped at 65536 so this is belt-and-braces.
- `STORED` generated column backfills existing rows automatically during the `ALTER` — on a large table this takes a table rewrite; run it during a quiet window. Check row count first: `SELECT count(*) FROM facts;`.
- Add the file to whatever list `schema/deploy_schema.sh` uses (read that script; it likely globs `schema/*.sql` in order — verify).

### Server change: `memory_search` (function outline)

Current behavior (read it before editing): authenticates, rate-limits, requires `embedding`, runs a pgvector `<=>` top-k query, returns hits via `_search_hit`.

New behavior, gated by env flag:

```python
SAGE_HYBRID_SEARCH = os.getenv("SAGE_HYBRID_SEARCH", "off") == "on"   # near other SAGE_* constants
RRF_K = 60   # standard RRF constant; same value the NapMem paper uses
```

Block-by-block inside `memory_search`:

1. **Auth / rate-limit / validation** — unchanged.
2. **Branch:** if `not SAGE_HYBRID_SEARCH or not req.query`: run the existing vector-only path unchanged and return. (This preserves exact current behavior for old clients that send no `query`, and gives instant rollback.)
3. **Hybrid path** — inside the existing `db_transaction(profile_id)` block, run two queries:
   - **Vector arm** (existing SQL, but fetch a deeper pool): `LIMIT $2` where `$2 = req.top_k * 4` (deeper pool → better fusion; cap at 50 to respect the existing `top_k <= 50` contract).
   - **Keyword arm** (new):
     ```sql
     SELECT f.id, f.text, f.fact_type, f.source,
            ts_rank(f.text_tsv, websearch_to_tsquery('english', $1)) AS rank
     FROM facts f
     WHERE f.text_tsv @@ websearch_to_tsquery('english', $1)
     ORDER BY rank DESC
     LIMIT $2
     ```
     Use `websearch_to_tsquery`, not `to_tsquery` — it never raises on user input (unbalanced quotes etc.).
     Apply the same `fact_type` filter the vector arm applies, if `req.fact_type` is set.
4. **Fuse** with a new module-level helper:
   ```python
   def _rrf_merge(vector_rows, keyword_rows, top_k: int) -> list[asyncpg.Record]:
   ```
   - Build `scores: dict[uuid, float]` and `best_row: dict[uuid, Record]`.
   - For each list, for each row at rank `i` (0-based): `scores[id] += 1.0 / (RRF_K + i + 1)`.
   - Keep whichever Record object you saw first for each id (they carry the same fields we return; the vector arm's `distance` is kept when present, else `None`).
   - Return top `top_k` ids by fused score, as their Records.
   - **Pure function, no I/O** — this is deliberately unit-testable without a database.
5. **Response shape** — unchanged (`_search_hit` per row). For keyword-only hits `distance` is absent: `_search_hit` must tolerate a missing `distance` key and emit `"score": null` for those rows rather than crash. Read `_search_hit` (line 344) and adjust: `row.get(...)`-style access via `dict(row)`.

### Why RRF and not score mixing
Cosine distance and `ts_rank` live on incomparable scales. RRF only uses *ranks*, so no tuning, no normalization, no magic weights. It's the boring, well-tested choice, and it's what the reference paper used.

### Tests
Add `tests/test_hybrid_search.py`:
- **Unit:** `_rrf_merge` — (a) item present in both arms outranks items in one arm; (b) respects `top_k`; (c) empty arms → empty result; (d) stable under duplicate ids.
- **Integration** (follow the pattern of `tests/gate_07_hnsw_perf.py` for DB fixtures): store a fact containing a distinctive token (e.g. `"PCA9685"`) with a *deliberately mismatched* embedding; assert vector-only search misses it in top-5 and hybrid search (flag on, query text supplied) finds it.
- Flag off → response identical to pre-change behavior (golden-file compare on a seeded store).

### Acceptance
- All gates in `tests/run_all_gates.py` still pass with the flag **off**.
- New tests pass with the flag **on**.
- `EXPLAIN ANALYZE` on the keyword arm shows the GIN index is used (paste output into the PR).

---

## Implementation notes (as built, 2026-07-19)

Two deviations from the spec above, both deliberate:

1. **`/memory/search` now returns a `score` field.** The spec assumed it existed; it didn't (only `distance`) — which is why the Task 1.4 client floor would have silently dropped everything. Additive, backward-compatible. Keyword-only hybrid hits return `score: null`; the client keeps those (exact-term evidence).
2. **Budget loop uses skip-and-continue, not break.** A fact that doesn't fit the remaining budget is skipped whole and later shorter facts may still fill the space — same whole-fact-or-nothing rule, better budget use.

Also as built: `prefetch` switched to `/api/v1/memory/context` (Task 1.3) and appends a "## Recent Conversation" block from episodic messages; hybrid RRF applies to both `memory_search` and `memory_context` (per plan review); the flag is read per-request (`_hybrid_enabled()`), so flipping `SAGE_HYBRID_SEARCH` needs no restart.

## Phase 1 rollback
Set `SAGE_HYBRID_SEARCH=off` (server) and revert the one client file. The `text_tsv` column and GIN index are inert and can stay.
