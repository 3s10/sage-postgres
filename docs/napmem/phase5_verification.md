# Phase 5 — Verification, Rollout, Cleanup

**Goal:** compare against **Phase 0 baseline** and prove memory improved without slowing agents down.
**Files touched:** `docs/napmem/results.md`, ops docs, optional CI extensions.
**Depends on:** Phase 0 baseline in `docs/napmem/baseline.md`; Phases 1–4 complete.

> Baseline capture lives in **`phase0_baseline.md`**, not here. This phase only re-runs the harness and writes the verdict.

---

## Step 1 — Re-run measurement harness

Same commands as Phase 0:

```bash
python scripts/bench_memory.py --mode prefetch --base-url ... --api-key ... --iterations 100
python scripts/eval_retrieval.py --base-url ... --api-key ... --out docs/napmem/final-retrieval.json
psql "$SAGE_DSN" -f scripts/report_storage.sql
```

Append outputs to `docs/napmem/results.md` with date and git SHA.

## Step 2 — Per-phase regression gates

After each phase merges, run and append to `results.md`:

| Check | Command | Pass condition |
|---|---|---|
| All existing gates | `python tests/run_all_gates.py` | green |
| Phase 0 harness unit tests | `pytest tests/test_phase0_harness.py` | green |
| Retrieval quality | `eval_retrieval.py` | hit@5 ≥ baseline (Phase 1+: expect improvement) |
| Latency | `bench_memory.py --mode prefetch` | p95 within ±10% of baseline |
| Storage trend | `report_storage.sql` | 2c+: zero new `agent_memory`/week |
| Provenance (2b+) | SQL in PRD §4 / phase0 notes | new extractions have `source_message_ids` |
| Worker health | worker logs, 1 week | no crash loops |
| Tool discipline (4) | phase4 acceptance | ≤2 calls/turn; passive agents unchanged |

### Composition SQL (after Phase 2c)

```sql
SELECT count(*) FROM facts
 WHERE fact_type = 'agent_memory'
   AND created_at > NOW() - INTERVAL '7 days';
-- must be 0

SELECT count(*) FROM facts
 WHERE cardinality(source_message_ids) = 0
   AND fact_type IN ('event', 'preference', 'instruction')
   AND created_at > NOW() - INTERVAL '7 days';
-- must be 0 for worker output
```

## Step 3 — Final report

Write `docs/napmem/results.md` conclusion answering:

- hit@5 improved ≥15% relative vs Phase 0?
- precision@5 and empty-correct rate improved?
- storage growth dropped ≥30%?
- prefetch p95 within ±10%?
- Verdict per phase: keep / tune / roll back.

## Step 4 — Operational cleanup (stretch)

1. README — worker deployment, env vars, rollback table from PLAN.md.
2. Legacy blob backfill — only if data shows old blobs pollute top-5.
3. Graph store decision — separate issue.
4. CI — ensure `test_phase0_harness.py` runs in pytest.

---

## Summary

SAGE stored raw turns as facts, truncated retrieval to 200 chars, and searched by vector only. NapMem restructures into a four-layer pyramid with hybrid search, background consolidation, and opt-in navigation for capable models. **Phase 0 captures the before picture; Phase 5 proves the after.**

---

## Status (2026-08-05)

Live Phase 5 capture recorded in [`results.md`](results.md) §"Phase 5 — live verification 2026-08-05".  
**Pass:** hit@5, precision@5, prefetch latency, Hermes smoke.  
**Open:** empty-correct 0.80 (target ≥0.90); storage snapshot not re-run.
