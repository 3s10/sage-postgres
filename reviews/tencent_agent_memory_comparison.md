# Comparative review: SAGE vs TencentDB-Agent-Memory

**Date:** 2026-08-02
**Verdict:** **NO ARCHITECTURAL CHANGE REQUIRED** — 5 targeted improvements, plus 1 P0 defect found during verification
**SAGE at:** `aa3ea7c` (2026-07-21)
**Compared against:** [`TencentCloud/TencentDB-Agent-Memory`](https://github.com/TencentCloud/TencentDB-Agent-Memory) @ `main`, 2026-08-02
**Method:** both repositories cloned and indexed with jCodeMunch-MCP; structural comparison plus targeted source reads

---

## Executive summary

The two systems converged on the same architecture independently. Tencent's
L0 conversation → L1 atom → L2 scenario → L3 persona is, layer for layer, SAGE's
messages → facts → topic tracks → profile doc. Both retrieve with BM25-or-FTS + vector + RRF.
SAGE reached that design in roughly one ninth of the code.

Three things Tencent has that SAGE genuinely lacks: **procedural memory (Skills)**, **context
offload**, and an **asset ACL model**. Of those, only the first is worth pursuing, and only as an
experiment.

Two things SAGE does materially better and must not trade away: **database-enforced tenant
isolation** and **write-boundary PII guarding**.

The five actionable findings became PRs #49–#53. Nothing here requires re-architecting SAGE.

---

## 1. Scale and shape

| | SAGE | TencentDB-Agent-Memory |
|---|---|---|
| Files | 97 | 684 |
| Symbols | ~830 | ~9,200 |
| Primary language | Python 51 files, SQL 18 | TypeScript 543 files, TSX 46 |
| Deployables | 1 server + 1 worker | 4 services (MemoryCore, MemoryKnowledge, MemoryPanel, MemoryProxy) + 2 SDKs |
| Storage | PostgreSQL only | SQLite / TencentDB VectorDB / MongoDB, pluggable |
| Tenant isolation | Postgres RLS + separate roles | Application-level |
| Test posture | 13 numbered deployment gates + unit suite | vitest units + a PersonaMem benchmark |

Scale difference is not by itself a criticism — Tencent is building a multi-tenant commercial
product with team ACLs, quota metering and a web console. SAGE is a single-operator memory
service. The comparison is only useful where the goals overlap, which is the memory core itself.

---

## 2. Layer-by-layer equivalence

| Tencent | SAGE | Assessment |
|---|---|---|
| L0 Conversation — raw, full context | `conversations` + `messages`, with attachments | Equivalent. SAGE additionally stores tool calls and reasoning traces. |
| L1 Atom — facts, preferences, constraints, events | `facts` with `fact_type IN (fact, event, preference, instruction, …)` | Equivalent taxonomy. **SAGE is ahead** on lifecycle: `status`/`superseded_by` make every automated reconciliation reversible, and `source_message_ids` gives provenance down to L0. |
| L1 dedup (`l1-dedup.ts`) | `reconcile_record()` in `sage_consolidate.py` | Equivalent — both LLM-driven against a similar-record candidate pool. |
| L2 Scenario — knowledge blocks per project | `topic_tracks` with narrative + `record_ids` | Equivalent. |
| L3 Core / Persona | `profiles.profile_doc` + `refresh_profile_doc()` | Equivalent. |
| Retrieval: BM25 + vector + RRF | FTS + pgvector + RRF (`RRF_K = 60`) | Equivalent. SAGE's is arguably cleaner — Postgres FTS means one engine, not a separate BM25 service (`bm25-client.ts` + `bm25-local.ts`). |

**Finding: there is no architectural gap in the memory pyramid.** SAGE built the same four
layers with the same retrieval strategy.

---

## 3. Where SAGE is ahead

### 3.1 Tenant isolation lives in the database

SAGE enforces isolation with Postgres RLS (`ENABLE`/`FORCE ROW LEVEL SECURITY` on every tenant
table), a separate `sage_app` role with column-scoped grants that cannot read `api_key_hash`, and
pgaudit. A tenant leak requires a Postgres failure or a missing policy — and `gate_02_rls_isolation.py`
tests exactly that.

Tencent enforces it in application code: `core/store/isolation.ts`,
`metadata/service/permission-checker.ts`, `metadata/service/user-visibility.ts`. One missed call
site leaks. This is a structural difference in blast radius, not a matter of code quality.

**Recommendation: do not adopt pluggable storage backends.** Postgres-only is what makes
RLS-based isolation possible; the moment SQLite is a supported backend, isolation has to move
into application code and SAGE inherits Tencent's failure mode.

### 3.2 PII guarding at the write boundary

`src/pii_guard.py` + `src/sage_guard.py` scan text, metadata **and attachments** before
persistence, with `gate_10_pii_reject.py` enforcing it. Tencent's `api-trace/api-sanitize.ts`
sanitizes API *traces* — observability output — not stored content.

For a system whose entire purpose is durable retention of conversation content, guarding at the
write boundary is the correct place, and SAGE is the only one of the two doing it.

### 3.3 Deterministic deployment gates

`gate_00_ddl_deploy` through `gate_12_ingest_import`, including PITR restore, TLS validation and
migration dry-run. These test properties that unit tests cannot. Tencent has no equivalent in
the repository.

### 3.4 Client-side embeddings

SAGE's server never chooses an embedding model — the client computes the 384-dim vector and the
server stores it, optionally verifying (`SAGE_VERIFY_STORE_EMBEDDINGS`, `EMBED_VERIFY_MIN_COSINE`).
Tencent's `core/store/embedding.ts` is 54 symbols of provider plumbing. SAGE's approach is both
smaller and harder to lock in.

---

## 4. Where Tencent is ahead

### 4.1 Procedural memory — the one real capability gap

All four of SAGE's record types are **declarative**: they describe what is true, never how to do
a thing. Tencent's Skill store extracts reusable procedures from conversations and tool-call
sequences, and gives them versions (`skill-versioning.ts`), trigger boundaries, resource files
(`skill-resource-store.ts`), permissions (`skill-permission.ts`) and a review workflow.

This is the only finding where SAGE lacks a *capability* rather than a convenience.

**But the raw material already exists in SAGE.** `instruction` records are procedural by
definition, `topic_tracks.record_ids` already groups related records, and Hermes already loads
markdown skill files. The gap is a projection, not a subsystem.

→ **PR #52** (`feat/skill-emit-experiment`) — a dry-run script that produces the projection so
its quality can be judged before anything is built. Explicit decision criteria; close the PR if
the output is poor.

### 4.2 Retrieval assembled and budgeted in one place

Tencent's contract: L2/L3 bootstrap the context, L1/L0 are the fallback, everything capped by
item count, character budget and timeout.

SAGE built all four layers and then assembled only two. `/memory/context` returned facts + a
hardcoded 20-message tail with **no size cap**; the profile doc and topic tracks needed two
further authenticated round trips, in separate transactions. The only budget in the system lived
in the bundled Python client.

→ **PR #49** (`feat/context-layered-budget`). Highest value-per-line finding in this review.

### 4.3 Continuous recall measurement

`metric-tracking-recall.ts` runs in production. SAGE measures retrieval only on demand against a
frozen golden set (`scripts/eval_retrieval.py`), which cannot see live drift.

→ **PR #50** (`feat/recall-telemetry`). Signal adopted; the five metric backends
(`otlp-backend.ts` 63 symbols, `console-backend.ts` 44, `noop-backend.ts` 43, ClickHouse, Kafka,
plus Langfuse *and* Opik tracers) were not.

### 4.4 An inspection surface

MemoryPanel answers "why did the agent recall that?" SAGE has `/api/v1/stats` — counts and bytes.

→ **PR #51** (`feat/memory-inspect-page`). Server-rendered HTML, no build step. The diagnostic
value is real; the React + Tailwind + Vite stack is not.

### 4.5 Context offload — **deliberately not adopted**

Tencent's `offload/`, `offload_server/` and `offload-client/` evict large tool outputs from the
live context window and re-inject pointers. Genuinely clever.

It is also **not a memory-store problem**. It belongs to whatever owns the context window — in
this deployment, Hermes. Building it into SAGE would make the memory service responsible for the
agent's prompt assembly, which is a boundary violation with no payoff.

### 4.6 Asset ACL model — not applicable yet

`private` / `team` / `restricted` / `agent` visibility with per-asset ACLs. SAGE's RLS already
provides `private`; the rest presupposes multiple humans sharing a deployment. YAGNI until that
is true.

---

## 5. What not to copy

| Tencent pattern | Why not |
|---|---|
| Pluggable storage backends | Forfeits RLS-based isolation — see §3.1 |
| Application-level tenant checks | Larger blast radius than a DB policy |
| Five observability backends | SAGE needs one signal, not a metrics platform |
| Quota / credit metering | SaaS billing concern; no SAGE analogue |
| Three near-duplicate prompt/parser trees | `offload/`, `offload_server/` and `offload-client/` each carry their own `parsers/l1-parser.ts`, `l15-parser.ts`, `l2-parser.ts` and `prompts/`. Real duplication, and a caution about what happens when a service is forked rather than shared. |
| A React console for read-only data | Server-rendered HTML answers the same question |

---

## 6. Findings → PRs

| # | Finding | PR | Branch | Priority |
|---|---|---|---|---|
| C1 | `/memory/context` uncapped and missing L2/L3 | [#49](https://github.com/3s10/sage-postgres/pull/49) | `feat/context-layered-budget` | P1 |
| C2 | No production recall signal | [#50](https://github.com/3s10/sage-postgres/pull/50) | `feat/recall-telemetry` | P2 |
| C3 | No inspection surface | [#51](https://github.com/3s10/sage-postgres/pull/51) | `feat/memory-inspect-page` | P2 |
| C4 | No procedural memory | [#52](https://github.com/3s10/sage-postgres/pull/52) | `feat/skill-emit-experiment` | P3 (experiment) |
| C5 | Retrieval buried in the server monolith | [#53](https://github.com/3s10/sage-postgres/pull/53) | `refactor/retrieval-module` | P3 |
| S1 | `profiles` column grant omits `id` — Phase 3 inert | [#57](https://github.com/3s10/sage-postgres/pull/57) | `fix/profile-id-column-grant` | **P0** |

Recommended merge order: **S1 → C1 → C2 → C3 → C5**, with C4 gated on its own decision criteria.
C5 rebases onto whatever lands before it.

### S1 was found by verification, not by reading

C1–C5 came from comparing two codebases. **S1 came from running the resulting tests against a
live PostgreSQL**, and it is the most serious item in this document.

`14_napmem_grants.sql` grants `sage_app` column-scoped access to `profile_doc` but not to `id`.
PostgreSQL checks column privileges against every column a statement references — including
ones appearing only in a `WHERE` clause — so all three Phase 3 code paths have been failing with
`permission denied for table profiles` since they shipped:

- `GET /api/v1/profile/doc`
- the worker's profile-doc read (`sage_consolidate.py:512`)
- the worker's profile-doc write (`sage_consolidate.py:544`)

The profile doc is injected into every agent system prompt, and the failure is silent — the
client falls back to an empty cache, the worker logs and continues. The full suite reports
**143 passed** on `main` against a live database with this bug present.

Two observations worth keeping, both of which generalise beyond this bug:

1. **The blind spot was the test role, not the test coverage.** A superuser DSN passes every
   grant assertion vacuously. Testing as `sage_app` is what exposed it.
2. **SAGE's isolation advantage over Tencent (§3.1) has a cost this illustrates.**
   Database-enforced boundaries fail closed and loudly at the SQL layer rather than silently at
   the application layer — which is the right trade — but it means grants are load-bearing
   code and need tests of their own. `tests/test_profile_doc_grants.py` is the first of those.

### Corrected during review

An earlier draft of this review claimed `SAGE_WORKERS > 1` silently multiplies the effective rate
limit across processes. **That is wrong.** `src/sage_mcp_server.py:79-83` hard-fails at import
with an explanatory message, and the ceiling is already documented as R3-P3
(`docs/napmem/pr-r3-p3-rate-limit-scaling.md`, merged as PR #45). No PR was opened.

---

## 7. Benchmark note

Tencent reports PersonaMem 48% → 76% with their system enabled. This is **not comparable** to
SAGE's `docs/napmem/phase1-retrieval.json` numbers: different benchmark, different task, different
harness, and their figure measures an end-to-end agent while SAGE's measures retrieval hit@5 in
isolation.

If a cross-system number is ever wanted, PersonaMem would have to be run against SAGE directly.
Nothing in this review does that, and no claim here rests on relative benchmark performance.

---

## 8. Verdict

**NO ARCHITECTURAL CHANGE REQUIRED.**

SAGE independently arrived at the same memory architecture as a much larger commercial system,
with better isolation guarantees and roughly a ninth of the code. The five findings are
refinements — one contract fix, two observability gaps, one experiment and one refactor — not
redesigns.

The single most important non-finding: **resist the pull toward Tencent's surface area.** Most of
their 684 files exist to serve multi-tenant SaaS requirements SAGE does not have, and adopting
the storage abstraction in particular would cost the isolation property that is currently SAGE's
strongest advantage.
