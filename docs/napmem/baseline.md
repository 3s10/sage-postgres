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

Starter golden set (`scripts/golden_queries.jsonl`, n=8). **Expand with Tristen-curated queries** before treating hit@5 as authoritative — several entries are placeholders not yet backed by stored facts.

| Category | n | hit@5 | precision@5 | MRR | empty-correct |
|---|---|---|---|---|---|
| exact | 2 | 0.50 | 0.50 | 0.50 | — |
| paraphrase | 2 | 0.50 | 0.10 | 0.10 | — |
| negative | 1 | 0.00 | 0.00 | 0.00 | 0.00 |
| event_vs_preference | 2 | 0.00 | 0.00 | 0.00 | 0.00 |
| recency | 1 | 0.00 | 0.00 | 0.00 | 0.00 |
| **overall** | **8** | **0.25** | **0.15** | **0.15** | **0.00** |

Eval latency (search only): p50 **61 ms**, p95 **66 ms**

Raw JSON: `baseline-retrieval.json`

### Per-query results

| Query | Category | Result |
|---|---|---|
| What is the SAGE memory service backed by? | paraphrase | FAIL |
| sage-postgres | exact | PASS |
| What is my pet iguana's name? | negative | FAIL (returned hits — should be empty) |
| What embedding model does SAGE use? | exact | FAIL |
| How does Hermes connect to long-term memory? | paraphrase | PASS |
| Did I attend a salsa fundraiser? | event_vs_preference | FAIL |
| Do I love salsa dancing? | event_vs_preference | FAIL (empty-correct fail — got hits) |
| What did we decide in the last turn? | recency | FAIL (vector-only; no episodic path yet) |

Summary line: `hit@5=0.250 n=8 p50=61ms p95=66ms precision@5=0.150 mrr=0.150`

---

## Storage

### Full snapshot (`report_storage.sql`)

**Not captured** — `psql` unavailable on Tristen-Mini; Postgres :5432 not exposed on tristen-MS-7A74 from this host.

Run on the **SAGE host** (where `SAGE_DSN` resolves):

```bash
psql "$SAGE_DSN" -f scripts/report_storage.sql
```

Paste output below when available:

```
(pending — run on tristen-MS-7A74)
```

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

1. **Latency floor is good** — ~60 ms p50 for search + embed on LAN is well within ±10% regression budget headroom.
2. **Retrieval quality is weak on starter golden set** — 25% hit@5; negative queries return spurious hits (no similarity threshold in prefetch/search path yet).
3. **Recency queries fail** — expected: `prefetch` uses `/memory/search` only, not episodic context.
4. **Golden set needs curation** — replace placeholder queries with facts known to exist in the profile before Phase 5 comparison.

Phase 1 may merge after expanding golden queries; latency and storage SQL should be re-run when on SAGE host.
