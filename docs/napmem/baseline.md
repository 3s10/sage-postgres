# NapMem baseline capture

**Captured:** _(fill on Phase 0 completion)_  
**Git SHA:** _(fill)_  
**SAGE host:** _(fill)_  
**Profile:** _(fill — API key name or profile id)_

> Do not edit historical numbers after later phases merge. Append comparisons to `results.md`.

---

## Latency (100 iterations)

| Mode | p50 (ms) | p95 (ms) | Command |
|---|---|---|---|
| SQL vector search | | | `bench_memory.py --mode sql` |
| HTTP `/memory/search` | | | `bench_memory.py --mode http-search` |
| Client prefetch sim | | | `bench_memory.py --mode prefetch` |

---

## Retrieval quality (`eval_retrieval.py`)

| Category | n | hit@5 | precision@5 | MRR | empty-correct |
|---|---|---|---|---|---|
| exact | | | | | |
| paraphrase | | | | | |
| negative | | | | | |
| event_vs_preference | | | | | |
| recency | | | | | |
| **overall** | | | | | |

Raw JSON: `baseline-retrieval.json`

---

## Storage (`report_storage.sql`)

```
(paste psql output)
```

---

## Hermes MemoryProvider contract

**Result:** PASS / FAIL / PARTIAL  
**Notes:**

---

## Extraction spike (Phase 2b gate)

**Result:** PASS / FAIL / pending  
**Date scored:**  
**Notes:**
