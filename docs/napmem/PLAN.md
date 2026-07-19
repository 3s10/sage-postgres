# Phased Plan: SAGE Memory Pyramid Restructure

Read `PRD.md` first. Each phase below is independently shippable, independently revertible, and gated by its own acceptance criteria. Do not start a phase until the previous phase's acceptance criteria pass — except Phase 1, which can run in parallel with nothing.

## Phase overview

| Phase | Name | Touches | Risk | New schema | Spec |
|---|---|---|---|---|---|
| 1 | Retrieval quick wins | client `prefetch`, server `/memory/search` | Low | `09_fts.sql` | `phase1_retrieval.md` |
| 2 | Typed records + provenance | client `sync_turn`, new worker `src/sage_consolidate.py` | Medium | `10_records.sql` | `phase2_records.md` |
| 3 | Topic tracks + profile doc | worker, 3 new server endpoints, client `prefetch` | Medium | `11_tracks.sql` | `phase3_consolidation.md` |
| 4 | Navigation tools (opt-in) | client `get_tool_schemas` + dispatch | Low (ships dark) | none | `phase4_navigation.md` |
| 5 | Verification + rollout | `scripts/`, measurement, cleanup | Low | none | `phase5_verification.md` |

## Dependency graph

```
Phase 1 ──────────────────────────┐
                                  ├──> Phase 5 (verifies everything)
Phase 2 ──> Phase 3 ──> Phase 4 ──┘
```

- Phase 1 is independent of everything. Ship it first; it is the fastest user-visible improvement.
- Phase 2 is the foundation: live episodic writes + the extraction worker. Phases 3 and 4 are meaningless without it.
- Phase 3 extends the Phase 2 worker; do not build tracks before records exist.
- Phase 4 only exposes (via tools) data that Phases 1–3 created. It ships dark.
- Phase 5, step 1 (baseline measurement) must actually run **before Phase 1 merges** — you cannot prove "no regression" without a baseline. It is listed last because its bulk (final evaluation) comes last.

## Ordering rationale (why this order and not another)

1. **Baseline first** (Phase 5 step 1): capture current hit@5, latency, storage numbers while the system is untouched.
2. **Quick wins next** (Phase 1): two contained changes, no worker, no new process. Confidence builder and immediate quality lift.
3. **Core change** (Phase 2): the biggest phase. Everything after depends on typed records existing.
4. **Derived layers** (Phase 3): pure background work; adds the cheap always-on profile context.
5. **Optional navigation** (Phase 4): smallest code, ships disabled, enabled per-agent by hand.
6. **Prove it** (Phase 5): re-run the baseline harness, compare, decide rollout/rollback per agent.

## Rollout strategy

- **Server changes** (Phases 1–3) deploy once on the SAGE host. All are backward-compatible: old clients keep working unchanged against the new server. Deploy server before clients, always.
- **Client changes** (Phases 1, 2, 3, 4) roll out per agent host via the existing installer (`client/hermes/memory_provider/install_memory_provider.ps1` / `install_connector.sh`). Roll one agent first (suggest: the Windows Hermes instance), watch for a day, then the rest.
- **Worker** (Phases 2–3) is one process on the SAGE host. Run it manually with `--once` during development; install as a scheduled task/systemd timer only after Phase 2 acceptance passes.
- **Feature flags** (all env vars, no code changes to flip):
  - `SAGE_HYBRID_SEARCH=on|off` (server, Phase 1) — off = old vector-only behavior.
  - `SAGE_CONSOLIDATE_INTERVAL` (worker, Phase 2) — unset/0 = worker exits immediately (single-run mode is `--once`).
  - `SAGE_TOOL_TIER=off|full` (client, Phase 4) — off is the default forever; full is per-agent opt-in.

## Rollback per phase

| Phase | Rollback action | Data cleanup needed? |
|---|---|---|
| 1 | `SAGE_HYBRID_SEARCH=off`; revert client file | No — `text_tsv` column is inert |
| 2 | Stop worker; revert client file (turns resume flowing as raw facts) | No — extracted facts are valid facts; `messages` rows are valid history |
| 3 | Stop worker's track/profile steps (flag or revert); client stops prepending profile block | No — tables sit inert |
| 4 | `SAGE_TOOL_TIER=off` | No |

Nothing in this plan hard-deletes data. Reconciliation *supersedes* (marks + links) rather than deletes, so every automated decision is inspectable and reversible.

## Estimated effort (junior dev, with these specs)

| Phase | Est. | Notes |
|---|---|---|
| 1 | 1–2 days | Half is testing the RRF SQL |
| 2 | 4–6 days | Worker + prompts + tests; the LLM plumbing is the long pole |
| 3 | 2–3 days | Reuses all Phase 2 plumbing |
| 4 | 1–2 days | Plus verifying the Hermes plugin tool API (assumption #3 in PRD) |
| 5 | 2 days | Harness + final report |

## Definition of done (whole project)

- All phase acceptance criteria pass.
- Phase 5 report shows: hit@5 improved, storage growth reduced, prefetch latency within ±10% of baseline.
- CI (`.github/workflows/ci.yml`) green with new tests included.
- `README`/ops docs updated with: worker deployment, new env vars, new endpoints.
