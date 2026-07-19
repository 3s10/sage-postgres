# Phase 0 — Measure & de-risk

**Goal:** capture a frozen before-picture and de-risk Phase 2/4 assumptions **before any NapMem code merges**.
**Files touched:** `scripts/bench_memory.py`, `scripts/eval_retrieval.py`, `scripts/golden_queries.jsonl`, `scripts/report_storage.sql`, `scripts/verify_hermes_memory_contract.py`, `docs/napmem/baseline.md`.
**Depends on:** live SAGE server + profile with representative facts (or CI seed profile for smoke runs).
**Blocks:** Phase 1 merge until Steps 0.1–0.3 complete on the production profile.

---

## Task 0.1 — Latency baseline

Run against the **live** server from an agent host (real network path):

```bash
# SQL path (local DSN, no HTTP)
python scripts/bench_memory.py --mode sql --iterations 100

# HTTP /memory/search (same path eval_retrieval uses)
python scripts/bench_memory.py --mode http-search \
  --base-url "$SAGE_BASE_URL" --api-key "$SAGE_API_KEY" --iterations 100

# Full client prefetch simulation (embed + search + format)
python scripts/bench_memory.py --mode prefetch \
  --base-url "$SAGE_BASE_URL" --api-key "$SAGE_API_KEY" --iterations 100
```

Record p50/p95 ms for each mode in `docs/napmem/baseline.md`.

### Acceptance

- All three modes run without error against live SAGE.
- Numbers recorded with date, git SHA, and host name.

---

## Task 0.2 — Golden retrieval set + harness

### Golden set (`scripts/golden_queries.jsonl`)

One JSON object per line:

```json
{"query": "...", "expect_substrings": ["..."], "category": "exact|paraphrase|negative|event_vs_preference|recency", "notes": "optional"}
```

Minimum 30 queries across categories (see PRD §4). Tristen curates from real history; devs may draft candidates from ingested facts for review.

Categories:

| Category | What it tests |
|---|---|
| `exact` | Names, IDs, paths → future hybrid FTS |
| `paraphrase` | Semantic recall → vector |
| `negative` | Unmentioned topic → empty/correct prefetch |
| `event_vs_preference` | Extraction taxonomy (Phase 2+) |
| `recency` | Session-local context (Phase 1+ context path) |

### Harness (`scripts/eval_retrieval.py`)

```bash
python scripts/eval_retrieval.py \
  --base-url "$SAGE_BASE_URL" --api-key "$SAGE_API_KEY" \
  --golden scripts/golden_queries.jsonl \
  --out docs/napmem/baseline-retrieval.json
```

Reports per category: **hit@5**, **precision@5**, **MRR**, **empty-correct rate** (for `negative` queries).

### Acceptance

- Harness runs against untouched system; JSON + summary line written.
- Baseline metrics copied into `docs/napmem/baseline.md`.

---

## Task 0.3 — Storage snapshot

```bash
psql "$SAGE_DSN" -f scripts/report_storage.sql
```

Paste output into `docs/napmem/baseline.md`. The `turns_last_7d` row is the denominator for "facts per 1,000 turns."

### Acceptance

- fact_type breakdown, table sizes, and 7-day `agent_memory` turn count recorded.

---

## Task 0.4 — Hermes MemoryProvider contract check

```bash
python scripts/verify_hermes_memory_contract.py \
  [--hermes-agent-path "C:/Users/tristen/AppData/Local/hermes/hermes-agent"]
```

Verifies:

1. `MemoryProvider` base class exposes tool-related hooks the harness calls.
2. `SagePostgresMemoryProvider` implements required methods (`get_tool_schemas`, etc.).
3. Documents whether `execute_tool` (or equivalent) exists for Phase 4 dispatch.

Record **PASS / FAIL / PARTIAL** in `docs/napmem/baseline.md`. **Block Phase 4** if FAIL.

Phase 4 Task 4.1 becomes: confirm this step still passes after harness updates.

---

## Task 0.5 — Extraction spike (before Phase 2b fleet rollout)

Manual gate — not automatable:

1. Export 50 recent turns from episodic store or live `agent_memory` blobs.
2. Run proposed `EXTRACTION_SYSTEM` prompt (see `phase2_records.md` Task 2.4) via Lemonade.
3. Human score each output 1–5 on: correct type, not over-generalized, provenance plausible.

**Pass:** ≥85% score ≥4. Blocks enabling worker on all profiles until pass.

Record date, scorer, and pass/fail in `docs/napmem/baseline.md`.

---

## Phase 0 rollback

N/A — read-only measurement. Delete `baseline.md` entries if captured on wrong system and re-run.

---

## Outputs checklist

Fill `docs/napmem/baseline.md`:

- [x] Git SHA and capture date
- [x] Latency p50/p95 (http-search, prefetch; sql mode skipped — Postgres not reachable from capture host)
- [x] Retrieval metrics by category (golden set v2, n=34, 2026-07-19)
- [x] Storage snapshot (via Hermes A2A → SSH, `SAGE_SCHEMA_DSN` — forced RLS blanks `sage_app` reads; see baseline.md)
- [x] Hermes contract: PARTIAL — `handle_tool_call` is the Phase 4 dispatch hook
- [ ] Extraction spike: pending (gates Phase 2b, not Phase 1)

Later phases append to `docs/napmem/results.md` against these frozen numbers.
