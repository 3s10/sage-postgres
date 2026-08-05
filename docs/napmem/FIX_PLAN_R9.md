# NapMem Fix Plan — Round 9 (post-R8 backlog)

**Date:** 2026-08-04  
**Base:** `main` after R8 train + PR #69 (embedding boundaries)

| Priority | ID | Status | Item |
|---|---|---|---|
| P0 | R9-E1 | **Merged #69** | Embedding boundary hardening (`sage_embeddings.py`) |
| P0 | R9-X1 | **Merged #69** | Rightmost XFF hop from trusted proxy |
| P1 | R9-A1 | **Merged #70** | Atomic `check_and_admit` (memory lock + postgres txn) |
| P1 | R9-C1 | **Merged #70** | `assemble_context_payload()` in `sage_context.py` |
| P2 | R9-D1 | **Merged #70** | Refresh R8 review/fix-plan docs |
| — | R9-P5 | **Partial 2026-08-05** | Phase 5 live eval from Windows Hermes client @ `f3524df`: hit@5=0.794 ✅, precision@5=0.514 ✅, empty-correct=0.80 ⚠️ (<0.90), prefetch p95=78ms ✅. See `docs/napmem/results.md`. Storage snapshot still open. |
| — | R9-S0 | Open | Live S0 baseline scores (`docs/skills/baseline.md`) |
| — | Skills | Open | Procedural memory Phase S1+ per `docs/skills/PLAN.md` |

## Production checklist (unchanged)

1. `SAGE_ENV=production` with loopback bind + PII on + verify on
2. `SAGE_RATE_LIMIT_BACKEND=postgres` when `SAGE_WORKERS > 1` or multi-replica
3. Deploy `schema/16_rate_limit.sql`
4. IoC-only key response via `scripts/sage_admin.py` (no HTTP rotate)
5. `tests/run_all_gates.py --require-live` exits 0 on deployment host

## Hermes plugin

**Ready** for turn-by-turn memory. Optional: `SAGE_TOOL_TIER=full`, consolidation worker for L2/L3 rollup.
