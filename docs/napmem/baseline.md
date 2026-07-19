# NapMem baseline capture

**Captured:** 2026-07-19 (from Tristen-Mini → `https://tristen-MS-7A74:8743`)  
**Git SHA:** `7a6dad9`  
**SAGE host:** tristen-MS-7A74 (HTTPS :8743, health 2.0.0)  
**Profile:** hermes-windows (`SAGE_AGENT_ID` in `~/.hermes/sage.env`)  
**Harness repo SHA at capture:** 7a6dad9

> Do not edit historical numbers after later phases merge. Append comparisons to `results.md`.

---

## Latency (100 iterations, client-side MiniLM embed + HTTP)

| Mode | p50 (ms) | p95 (ms) | mean (ms) |
|---|---|---|---|
| HTTP `/memory/search` | 59.1 | 65.5 | 57.6 |
| Client prefetch sim (embed + search + format) | 60.0 | 73.4 | 62.9 |
| SQL vector search (local DSN) | _skipped_ | _skipped_ | Postgres not reachable from capture host |

Commands:

```bash
python scripts/bench_memory.py --mode http-search --iterations 100
python scripts/bench_memory.py --mode prefetch --iterations 100
```

---

## Retrieval quality (`eval_retrieval.py`)

**Golden set v2** (`scripts/golden_queries.jsonl`, n=34, captured 2026-07-19). Curated against facts confirmed present in the live store (probed via `/memory/search` before writing queries). Covers GRC (NIST 800-171 / CMMC / ISO 27001 / CISM / SIEM), the Omada network, the SAGE server host, Lemonade model config, and the SDR bridge, across all five categories. **This is the authoritative baseline for Phase 5 comparison.**

> The earlier n=8 starter-set run (`hit@5=0.250`, superseded) contained placeholder queries not backed by stored facts; do not compare against it.

| Category | n | hit@5 | precision@5 | MRR | empty-correct |
|---|---|---|---|---|---|
| exact | 8 | 0.50 | 0.33 | 0.50 | — |
| paraphrase | 15 | 0.73 | 0.23 | 0.52 | — |
| negative | 5 | 0.00 | 0.00 | 0.00 | 0.00 |
| event_vs_preference | 4 | 0.50 | 0.30 | 0.50 | 0.00 |
| recency | 2 | 0.50 | 0.20 | 0.17 | 0.00 |
| **overall** | **34** | **0.53** | **0.22** | **0.42** | **0.00** |

Eval latency (search only): p50 **53 ms**, p95 **76 ms**

Raw JSON: `baseline-retrieval.json`. Summary line: `hit@5=0.529 n=34 p50=53ms p95=76ms precision@5=0.224 mrr=0.418`

### Failures (13/34) and which phase should fix each

| Query | Category | Expected fix |
|---|---|---|
| CMMC 2.0 physical access devices control | exact | Phase 1 hybrid FTS (`PhysicalAccessDevices` token) |
| qwen3.5-4b-FLM | exact | Phase 1 hybrid FTS (exact model ID; paraphrase form of same fact PASSES) |
| sage-mcp.service port | exact | Phase 1 hybrid FTS (`8744`) |
| LM Studio port 1234 | exact | Phase 1 hybrid FTS |
| What is the SAGE memory service backed by? | paraphrase | Phase 2 typed records (buried under turn-blob noise) |
| What framework did we generate security policies for? | paraphrase | Phase 1 hybrid + Phase 2 records |
| How do agents on the Linux box connect to the memory service? | paraphrase | Phase 2 records |
| What embedding model does SAGE use? | paraphrase | Phase 2 (fact not yet stored — extraction should capture it) |
| All 5 negative queries | negative | Phase 1 Task 1.4 similarity floor (server returns top-k unconditionally) |
| What is my favorite LLM? / Do I love salsa dancing? | event_vs_preference | Phase 1 Task 1.4 floor + Phase 2 typed extraction |
| What did we decide in the last turn? | recency | Phase 1 Task 1.3 context path (episodic recency) |

### Baseline failure-mode summary

1. **Every negative query fails** — the server has no similarity threshold, so top-k always returns *something*. `empty-correct = 0.00` across the board is the single clearest Phase 1 target (Task 1.4).
2. **Exact identifiers split 50/50** — vector-only search finds some IDs, misses others (`qwen3.5-4b-FLM` fails as an exact query while its paraphrase passes). Classic FTS gap (Task 1.2).
3. **Paraphrase is the strongest category (0.73)** — MiniLM does its job when a real fact exists; the misses are noise-burial (turn blobs outranking real facts) which Phase 2 addresses.
4. **Recency splits** — semantic "recent change" works when a fact exists; true session recency needs the episodic context path (Task 1.3).

---

## Storage

### Full snapshot (`report_storage.sql`)

**Captured 2026-07-19** via Hermes A2A → SSH → psql on tristen-MS-7A74 (PostgreSQL 16.14, db `sage`).
**Method note:** ran under `SAGE_SCHEMA_DSN` (postgres, BYPASSRLS). The `sage_app` DSN returns **0 rows** for these queries — forced RLS with no `app.current_profile_id` set collapses every predicate to `profile_id = NULL`. `report_storage.sql` now documents this.

```
  fact_type   |  n   | text_bytes
--------------+------+------------
 agent_memory | 1497 | 224 kB
 concept      |  771 | 40 kB
 evidence     |  191 | 18 kB
 user_profile |    1 | 59 bytes

 facts_total | embeddings_total | messages_total
-------------+------------------+----------------
 2208 kB     | 10 MB            | 992 kB

 turns_last_7d
---------------
           418
```

Additional stats from the same run: `facts` has 2,461 live / 310 dead tuples (~11% dead — watch autovacuum, no action taken).

**Interpretation:**
- **Turn blobs are already 61% of the store by count** (1,497 of 2,460 facts) and growing at ~418/week (~60/day) — one per `sync_turn`. This is the Phase 2 target, measured.
- **Embeddings dominate storage**: `fact_embeddings_384` at 10 MB is ~4.5× the facts table. Every redundant blob costs ~4 KB of vector on top of its text — the reconciliation dedup savings are mostly *embedding* savings.
- Growth denominator frozen: **418 agent_memory facts / 7 days**. Phase 2c success = this number goes to 0; Phase 5's "facts per 1,000 turns" compares extracted-fact volume against this rate.

### API sample (top-10 × 8 probe queries, not exhaustive)

Sampled retrieval hits (80 rows, duplicates across queries):

| fact_type | hit count in sample |
|---|---|
| concept | 76 |
| evidence | 2 |
| agent_memory | 2 |

Example top hits: short `concept` labels (`PS`, `Implementation`, `Requirements`, `IR`, `Assessment`).

---

## Hermes MemoryProvider contract

**Result:** PARTIAL (ready for Phase 0; implement dispatch in Phase 4)

- `SagePostgresMemoryProvider`: all required methods present
- Hermes base (`hermes-agent`): tool hooks include **`get_tool_schemas`**, **`handle_tool_call`** (not `execute_tool`)
- Phase 4 dispatch should implement **`handle_tool_call`** to match Hermes harness

Command: `python scripts/verify_hermes_memory_contract.py --hermes-agent-path "%LOCALAPPDATA%/hermes/hermes-agent"`

---

## Extraction spike (Phase 2b gate)

**Result:** pending  
**Date scored:** —  
**Notes:** Run before enabling worker fleet-wide (see `phase0_baseline.md` Task 0.5).

---

## Baseline interpretation (pre-NapMem)

1. **Latency floor is good** — ~53–60 ms p50 for search + embed on LAN; plenty of headroom under the ±10% regression budget.
2. **Retrieval quality: hit@5 = 0.53 on the curated set** — Phase 5 target is ≥ 0.61 (+15% relative).
3. **Negative-query behavior is the worst failure mode** (0.00 empty-correct) — fixed by the Phase 1 similarity floor, no LLM needed.
4. **Exact-identifier misses** confirm the hybrid FTS motivation with live data.
5. **Golden set v2 is curated and authoritative** (2026-07-19). Phase 1 may merge. Storage SQL still pending — run on the SAGE host (tristen-MS-7A74).
