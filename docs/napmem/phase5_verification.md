# Phase 5 — Verification, Rollout, Cleanup

**Goal:** prove with numbers that the restructure improved memory quality and did NOT slow anything down — the explicit success condition of this project. Then finish the operational loose ends.
**Files touched:** `scripts/bench_memory.py` (extend), new `scripts/eval_retrieval.py`, new `scripts/report_storage.sql`, ops docs.
**Depends on:** Step 1 runs BEFORE Phase 1. Steps 2+ run after each phase and at the end.

---

## Step 1 — Baseline capture (DO THIS FIRST, before any other phase merges)

You cannot claim "no regression" without a before-picture. Capture, on the live system, into `docs/napmem/baseline.md`:

1. **Latency:** run `scripts/bench_memory.py` (it exists — read it; extend only if it doesn't already measure the search path) against the live server. Record p50/p95 for `/memory/search` and, separately, wall-time of a full client `prefetch` (embed + HTTP + format) — 100 iterations, from an agent host, over the real network.
2. **Storage:** run `scripts/report_storage.sql` (create it in this step):
   ```sql
   -- Storage + composition snapshot. Run: psql "$SAGE_DSN" -f scripts/report_storage.sql
   SELECT fact_type, count(*), pg_size_pretty(sum(octet_length(text))::bigint) AS text_bytes
   FROM facts GROUP BY fact_type ORDER BY 2 DESC;
   SELECT pg_size_pretty(pg_total_relation_size('facts')) AS facts_total,
          pg_size_pretty(pg_total_relation_size('fact_embeddings_384')) AS embeddings_total,
          pg_size_pretty(pg_total_relation_size('messages')) AS messages_total;
   SELECT count(*) AS turns_last_7d FROM facts
   WHERE fact_type='agent_memory' AND created_at > NOW() - INTERVAL '7 days';
   ```
   The last query is the "facts per 1,000 turns" denominator source.
3. **Retrieval quality:** build the golden set (Step 2) and run it against the untouched system first.

## Step 2 — Golden retrieval set + `scripts/eval_retrieval.py`

### The golden set (`scripts/golden_queries.jsonl`)
30–50 lines of `{"query": "...", "expect_substrings": ["...", "..."]}` — real questions you'd ask your agents, each with 1–3 substrings that a correct memory retrieval must contain (case-insensitive). Source them from real history: past sessions, MEMORY.md content, project facts ("what OD constraint do the OpenScan trays have?", "which repo did we purge a leaked .env from?"). Tristen writes/curates these — they encode what "good memory" means for this user; a dev can draft candidates from ingested data for Tristen to prune.

### `scripts/eval_retrieval.py` (new, ~100 lines)
```python
"""Retrieval quality harness. Usage:
   python scripts/eval_retrieval.py --base-url https://sage:8744 --api-key ... \
       [--hybrid on|off] [--out results.json]
Computes hit@5: fraction of golden queries where any top-5 result contains
all expect_substrings of that query. Prints per-query pass/fail + summary."""
```
Outline:
1. Load `golden_queries.jsonl`. Load MiniLM once (reuse `EmbeddingGenerator` from `src/hermes_ingest.py`).
2. For each query: embed, POST `/api/v1/memory/search` (send BOTH `query` text and `embedding`, top_k=5), check substrings against returned texts.
3. Emit: per-query result lines, `hit@5` summary, mean request latency. `--out` writes JSON for diffing runs.
4. Exit code 0 always (it's a report, not a gate) — but print a diff-friendly single summary line: `hit@5=0.73 n=41 p50=45ms p95=110ms`.

## Step 3 — Per-phase regression gates

After each phase merges, run and append results to `docs/napmem/results.md`:

| Check | Command | Pass condition |
|---|---|---|
| All existing gates | `python tests/run_all_gates.py` | green |
| Retrieval quality | `eval_retrieval.py` | hit@5 ≥ baseline (Phase 1: expect improvement) |
| Latency | `bench_memory.py` + prefetch timing | p95 within ±10% of baseline |
| Storage trend | `report_storage.sql` | Phase 2+: `agent_memory` blob growth ~0; typed-fact bytes ≪ old blob rate |
| Worker health | worker logs, 1 week | 0 crash loops; skipped/stored/merged ratios look sane |
| Tool discipline (Phase 4 only) | acceptance tests in phase4 doc | ≤2/10 spurious calls; passive agents byte-identical behavior |

## Step 4 — Final report

Write `docs/napmem/results.md` conclusion section answering, with numbers, the original question:
- Did hit@5 improve ≥15% relative? (PRD metric)
- Did storage growth drop ≥30%? (PRD metric)
- Is prefetch p95 within ±10%? (PRD metric — the "won't slow everything down" proof)
- Verdict per phase: keep / tune / roll back.

## Step 5 — Operational cleanup (stretch, in order of value)

1. **Ops docs:** README section — worker deployment (schedule mechanism chosen in Phase 2), all new env vars (`SAGE_HYBRID_SEARCH`, `SAGE_LLM_URL`, `SAGE_LLM_MODEL`, `SAGE_CONSOLIDATE_INTERVAL`, `SAGE_TOOL_TIER`), new endpoints, rollback table from PLAN.md.
2. **Legacy blob cleanup (optional):** the pre-Phase-2 `agent_memory` turn blobs still exist. Option A (default): leave them — they're still searchable and harmless, and `prune(days=180)`-style retention (see `schema/08_retention.sql`) ages them out naturally. Option B: a one-shot script feeding old blobs through the Phase 2 extractor, then superseding the blob. Only do B if Step 3's quality numbers show old blobs polluting top-5 results. Decide from data, not tidiness.
3. **Graph store decision:** `nodes`/`edges` remain unused after this project. File a separate issue: delete or adopt. Not this project's call.
4. **CI:** add the new test files to `.github/workflows/ci.yml` if it enumerates tests explicitly (read it; if it just runs pytest, nothing to do). Consider adding `eval_retrieval.py --hybrid on` as a CI smoke test against the seeded CI profile (`tests/seed_ci_profile.py` exists — extend its seed data with a few golden-query-answerable facts).

---

## The one-paragraph summary of the whole project (for anyone landing here first)

SAGE stored raw conversation turns as "facts" and retrieved them by vector similarity alone, truncated to 200 characters — memory that grew without bound and returned partial evidence. This project restructured it into the four-layer pyramid from the NapMem paper (arXiv 2607.05794): raw messages at the base, compact typed facts with provenance above them, topic narratives above that, and a single always-injected profile doc on top — built by a background worker so no agent ever waits on it, searched by hybrid keyword+vector fusion, and navigable via opt-in tools for agents whose models are big enough to navigate well (the paper shows small untrained models navigate badly, so they keep the fast passive path). Phase 5 exists to prove, with before/after numbers, that memory got better and nothing got slower.
