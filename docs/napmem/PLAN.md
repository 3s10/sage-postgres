# Phased Plan: SAGE Memory Pyramid Restructure

Read `PRD.md` first, then complete **`phase0_baseline.md`** before merging Phase 1.

Each phase is independently shippable, independently revertible, and gated by acceptance criteria.

## Phase overview

| Phase | Name | Touches | Risk | New schema | Spec |
|---|---|---|---|---|---|
| **0** | Measure & de-risk | `scripts/`, `docs/napmem/baseline.md` | Low | none | `phase0_baseline.md` |
| 1 | Retrieval quick wins | client `prefetch`, server search + context | Low | `09_fts.sql` | `phase1_retrieval.md` |
| 2a | Episodic dual-write | client `sync_turn` | Medium | (uses `04_episodic`) | `phase2_records.md` |
| 2b | Worker + typed facts | `sage_consolidate.py`, schema | Medium | `10_records.sql` | `phase2_records.md` |
| 2c | Retire turn blobs | client + server search defaults | Low | none | `phase2_records.md` |
| 3 | Profile doc, then tracks | worker, endpoints, client | Medium | `11_tracks.sql` | `phase3_consolidation.md` |
| 4 | Navigation tools (opt-in) | client tools + dispatch | Low (ships dark) | none | `phase4_navigation.md` |
| 5 | Verify vs Phase 0 | `results.md`, ops docs | Low | none | `phase5_verification.md` |

## Dependency graph

```
Phase 0 ──> Phase 1 ─────────────────────────┐
              │                               │
              └──> Phase 2a ──> 2b ──> 2c ──> Phase 3 ──> Phase 4 ──> Phase 5
```

- **Phase 0 blocks Phase 1.** No regression claims without baseline.
- Phase 1 is independent of Phase 2+ but should follow Phase 0.
- **Phase 2a** writes episodic messages while keeping legacy `agent_memory` facts (no retrieval cliff).
- **Phase 2b** adds worker + typed facts; validate on one profile before fleet.
- **Phase 2c** stops turn blobs and excludes them from default search.
- Phase 3 builds profile doc **before** topic tracks (higher ROI first).
- Phase 4 ships dark; Hermes contract verified in Phase 0.
- Phase 5 compares against frozen Phase 0 numbers only.

## Ordering rationale

1. **Baseline first (Phase 0):** hit@5, latency, storage on untouched system.
2. **Quick wins (Phase 1):** truncation, hybrid search, context path, similarity threshold.
3. **Dual-write (2a):** episodic store live without losing retrieval.
4. **Core worker (2b):** typed facts + provenance + reconciliation.
5. **Retire blobs (2c):** after extraction quality gate passes.
6. **Upper pyramid (3):** profile doc, then topic tracks.
7. **Optional navigation (4):** tools for capable models only.
8. **Prove it (5):** re-run harness, write verdict.

## Rollout strategy

- **Server first** for Phases 1–3; old clients keep working.
- **Client rollout** per agent via existing installer scripts; one agent first, watch 24h.
- **Worker:** manual `--once` during 2b; schedule only after acceptance.
- **Feature flags:**
  - `SAGE_HYBRID_SEARCH=on|off` (server, Phase 1)
  - `SAGE_LEGACY_TURN_FACTS=on|off` (client, 2a on → 2c off)
  - `SAGE_EXCLUDE_LEGACY=on|off` (server, Phase 2c)
  - `SAGE_CONSOLIDATE_INTERVAL` (worker, Phase 2b)
  - `SAGE_TOOL_TIER=off|full` (client, Phase 4)

## Rollback per phase

| Phase | Rollback | Data loss? |
|---|---|---|
| 0 | Re-run baseline | No |
| 1 | `SAGE_HYBRID_SEARCH=off`; revert client | No |
| 2a | Revert client to turn-blob only | No |
| 2b | Stop worker | No — facts + messages remain |
| 2c | `SAGE_LEGACY_TURN_FACTS=on`; `SAGE_EXCLUDE_LEGACY=off` | No |
| 3 | Stop worker track/profile steps | No |
| 4 | `SAGE_TOOL_TIER=off` | No |

## Estimated effort (junior dev)

| Phase | Est. |
|---|---|
| 0 | 1–2 days |
| 1 | 1–2 days |
| 2a | 1 day |
| 2b | 4–6 days |
| 2c | 0.5 day |
| 3 | 2–3 days |
| 4 | 1–2 days |
| 5 | 1–2 days |

## Definition of done

- Phase 0 baseline captured in `docs/napmem/baseline.md`.
- All phase acceptance criteria pass.
- Phase 5 report: hit@5 improved, storage growth reduced, prefetch p95 within ±10% of baseline.
- CI green including NapMem tests (see `FIX_PLAN.md` F-I7) and `tests/test_phase0_harness.py`.
- README/ops docs list new env vars and worker deployment.
- Adversarial review blockers (C1–C3) closed before fleet worker rollout — see `ADVERSARIAL_REVIEW.md`.
