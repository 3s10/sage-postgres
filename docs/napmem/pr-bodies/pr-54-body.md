## Summary

Documentation only. Records the comparative review of SAGE against [`TencentCloud/TencentDB-Agent-Memory`](https://github.com/TencentCloud/TencentDB-Agent-Memory) that produced PRs #49–#53.

**Verdict: NO ARCHITECTURAL CHANGE REQUIRED.**

## Why this document exists

PRs #49–#53 each explain *what* they change. None of them explains why those five and not fifty — or, more importantly, **why the other things Tencent has were deliberately rejected**. Without that written down, the next person to read their repo re-derives the same analysis and possibly reaches a different answer about pluggable storage backends.

## Headline findings

**The two systems converged independently.** Tencent's L0 conversation → L1 atom → L2 scenario → L3 persona is, layer for layer, SAGE's messages → facts → topic tracks → profile doc. Both retrieve with BM25-or-FTS + vector + RRF. SAGE got there in ~1/9th the code (97 files vs 684).

**Where SAGE is ahead, and must stay:**

- **Tenant isolation is in the database** — RLS + separate roles + column-scoped grants. Tencent's lives in `isolation.ts` / `permission-checker.ts` / `user-visibility.ts`; one missed call site leaks. Structural difference in blast radius, not code quality.
- **PII guarding at the write boundary** — SAGE scans text, metadata *and* attachments before persistence. Tencent sanitizes API *traces*, not stored content.
- Deterministic deployment gates; client-side embeddings.

**Where Tencent is ahead:**

- Procedural memory (Skills) — the only true *capability* gap → #52
- Layered, budgeted retrieval assembly → #49
- Continuous recall measurement → #50
- An inspection surface → #51

**Deliberately not adopted**, with reasoning in §4.5–§5: context offload (belongs to whatever owns the context window — Hermes — not the memory store), the asset ACL model (YAGNI until multiple humans share a deployment), and **pluggable storage backends** — the moment SQLite is a supported backend, isolation has to move into application code and SAGE inherits Tencent's failure mode.

## Contains a P0 found during verification

§6 records **R7-S1 ([#57](https://github.com/3s10/sage-postgres/pull/57))**, which did *not* come from comparing codebases — it came from running the resulting tests against a live PostgreSQL. `14_napmem_grants.sql` grants `sage_app` column-scoped access to `profile_doc` but not `id`, and PostgreSQL checks column privileges against every referenced column including `WHERE` clauses. All three Phase 3 paths have been failing silently since they shipped, so the profile doc — injected into every agent system prompt — has never been readable or writable by the application role.

The doc also draws the general lesson: the blind spot was the *test role*, not the test coverage. A superuser DSN passes every grant assertion vacuously.

## Contains a correction

§6 records that an earlier draft of this review wrongly claimed `SAGE_WORKERS > 1` silently multiplies the rate limit across processes. `src/sage_mcp_server.py:79-83` already hard-fails at import, and the ceiling is documented as R3-P3 (PR #45). No PR was opened. Kept in the document so the corrected claim doesn't resurface.

## Also flagged: benchmark incomparability

Tencent reports PersonaMem 48% → 76%. §7 states plainly that this is **not comparable** to SAGE's `phase1-retrieval.json` numbers — different benchmark, task and harness, and theirs measures an end-to-end agent while SAGE's measures retrieval hit@5 in isolation. No claim in the review rests on relative benchmark performance.

## Files changed

| File | Change |
|---|---|
| `reviews/tencent_agent_memory_comparison.md` | **New** — the full review |
| `reviews/README.md` | Index row added |

No code. No behaviour change.

## How to verify (junior dev)

```bash
git checkout docs/tencent-memory-comparison
```

Read `reviews/tencent_agent_memory_comparison.md` §6 and confirm each of the five findings maps to an open PR (#49–#53). Every structural claim about the Tencent repo cites a file path you can check against their `main`.

To reproduce the comparison yourself:

```bash
git clone --depth 1 https://github.com/TencentCloud/TencentDB-Agent-Memory
# then index both repos and compare — method is described at the top of the doc
```

## Definition of done

- [ ] Every finding in §6 maps to an open PR
- [ ] Every "do not copy" entry in §5 states *why*
- [ ] The rate-limit correction is recorded, not quietly dropped
- [ ] Benchmark incomparability is stated explicitly
- [ ] `reviews/README.md` index row added

## Merge order

Independent — docs only, no conflicts with any code PR. Can merge first; PRs #49–#53 all link to it.
