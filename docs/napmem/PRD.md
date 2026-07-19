# PRD: SAGE Memory Pyramid Restructure ("NapMem-lite")

**Status:** Draft for review
**Author:** Claude (with Tristen), 2026-07-19
**Source research:** arXiv 2607.05794 — *From Passive Retrieval to Active Memory Navigation* (NapMem, Alibaba/Qwen, July 2026)
**Repo:** `3s10/sage-postgres` @ `9f78ed1`

---

## 1. The Five Ws

**WHO** is this for?
- Primary: the Hermes agents (Windows + Linux instances) and every other local-network agent that uses SAGE as its long-term memory via the `SagePostgresMemoryProvider` plugin.
- Secondary: Tristen, as operator — better memory quality, bounded storage growth, observable behavior.
- Implementers: any developer (junior-level OK) following the phase specs in this folder.

**WHAT** are we building?
A four-layer "memory pyramid" inside the existing SAGE Postgres service, adapted from the NapMem paper:

| Layer | NapMem name | SAGE implementation |
|---|---|---|
| 1 (base) | Raw conversations | Existing episodic store (`conversations`, `messages`) — live turns start flowing into it (today they don't) |
| 2 | Typed memory records | Existing `facts` table, upgraded: typed extraction + reconciliation replaces raw-turn dumping |
| 3 | Topic tracks | New `topic_tracks` table, maintained by a background worker |
| 4 (top) | User profile | New `profile_doc` text column on `profiles`, maintained by the same worker |

Plus: hybrid (keyword + vector) retrieval, provenance links from every fact back to its source messages, and an **opt-in** set of memory tools for agents running models capable of using them.

**WHY** are we doing it? (the problems in today's code)
1. `sync_turn` stores every raw "User: …\nAssistant: …" turn as one `agent_memory` fact. No extraction, no dedup. The fact store grows unbounded and retrieval precision decays as near-duplicate blobs crowd the top-k. *(client/hermes/memory_provider/__init__.py:139)*
2. `prefetch` truncates each retrieved fact to 200 characters. The agent gets partial evidence and has no way to see more — exactly the failure mode the NapMem paper demonstrates. *(__init__.py:118)*
3. Retrieval is cosine-only over 384-dim MiniLM embeddings, which are weak on exact names, IDs, and rare terms. Postgres full-text search is sitting unused.
4. Live conversations never reach the episodic store (only historical SQLite ingests do, via `hermes_ingest.py`), so there is no evidence trail from a remembered fact back to the conversation that produced it.
5. The paper's ablations show structured multi-granularity memory beats flat memory (62.7 vs 59.3 avg for Mem0-style flat) at ~2x less storage.

**WHY NOT** the paper's headline feature (RL-trained navigation)?
The paper's own ablation: an **untrained** small model given memory tools scored *worse* than passive retrieval (48.4 vs 54.1 avg). Our fleet is mostly small local models (Qwen/Llama via Lemonade). We cannot GRPO-train them. Therefore: passive retrieval stays the default for every agent; navigation tools ship dark and are enabled per-agent only for frontier/large models (Phase 4).

**WHEN** does each piece land? Five phases, strictly ordered (see PLAN.md). Each phase is independently shippable and independently revertible. Phase 1 is pure quick-wins; Phase 2 is the core change; Phases 3–4 build on 2; Phase 5 proves the whole thing didn't make anything slower.

**WHERE** does the code live?
- Server + worker: `src/` on the SAGE host (same machine as Postgres + FastAPI).
- Schema migrations: `schema/09_*.sql` onward (additive only).
- Client changes: `client/hermes/memory_provider/__init__.py` (deployed to each agent host by the existing installer scripts).
- LLM calls (extraction/reconciliation/summarization): a local OpenAI-compatible endpoint (Lemonade), configured by env var — never a cloud API, because memory content is personal data and the PII guard's whole point is keeping it local.

---

## 2. Goals

1. **Bounded, higher-quality memory.** Typed, deduplicated facts instead of raw turn blobs. Target: ≥30% reduction in stored fact bytes per week of use; measurable improvement in retrieval hit-rate on a golden query set (Phase 5 harness).
2. **Provenance.** Every extracted fact carries the UUIDs of the messages it came from. "Why do you believe that?" becomes answerable.
3. **No latency regression for any agent.** The default path stays: 1 local embed + 1 HTTP call per turn. All LLM-driven consolidation runs in a background worker, never in the request path.
4. **Better recall on exact terms** via hybrid FTS+vector retrieval.
5. **Optional navigation** for capable models, individually enabled, with the passive path as the permanent floor.

## 3. Non-Goals

- **No RL training.** Out of scope entirely.
- **No new services.** The worker is a Python process on the SAGE host (cron/systemd/loop), not a queue, not Celery, not Kafka.
- **No new Python dependencies** beyond what `pyproject.toml` already declares. Postgres features over app code.
- **No graph-store work.** `schema/02_graph.sql` (nodes/edges) stays as-is; topic tracks are plain rows, not graph nodes. If the graph store stays unused after this project, deleting it is a separate decision.
- **No tenancy changes.** Profiles, RLS, API keys, PII guard, rate limiting all stay exactly as they are. Every new table gets the same RLS pattern.
- **No change to the embedding model** (MiniLM-384). Changing it invalidates every stored vector; separate project.

## 4. Success Metrics (measured by Phase 5 harness)

| Metric | Baseline (measure first!) | Target |
|---|---|---|
| Retrieval hit@5 on golden query set | TBD in Phase 5, step 1 | +15% relative |
| Fact-store growth per 1,000 turns | TBD | −30% or better |
| `prefetch` p95 latency | TBD (~current) | No regression (±10%) |
| Facts with provenance links | 0% | 100% of newly extracted facts |
| Worker cycle survives crash/restart | n/a | Yes (checkpoint-resume proven by test) |

## 5. Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Extraction LLM produces garbage records | Strict JSON schema validation; invalid output → skip batch, log, retry next cycle. Records are additive; bad ones can be deleted. |
| Reconciliation merges two facts that shouldn't merge | Conservative prompt (default action: `store`); `superseded_by` keeps the old row — nothing is hard-deleted, so every merge is reversible. |
| Worker and live writes race | Per-profile Postgres advisory lock (pattern already exists: `hermes_ingest._acquire_profile_lock`). |
| Event evidence upgraded to stable preference (paper's failure case) | `event` and `preference` are distinct fact types; extraction prompt explicitly forbids inferring preferences from single events. |
| Tool-enabled small model spams memory calls | Tools ship dark (`SAGE_TOOL_TIER=off` default); per-agent opt-in; Phase 4 acceptance includes a no-spurious-calls check. |
| Migration breaks existing rows | All migrations are additive (new columns with defaults, new tables). Rollback = feature-flag off; columns can stay. |

## 6. Assumptions (correct these before Phase 2 starts)

1. The consolidation worker runs on the SAGE host and reaches Lemonade at an OpenAI-compatible `/v1/chat/completions` URL set by `SAGE_LLM_URL`.
2. Agents currently authenticate to one shared profile (or a small number); the worker iterates all profiles it finds — per-profile behavior is identical either way.
3. The Hermes `MemoryProvider` plugin interface supports returning tool schemas and receiving tool-execution callbacks (Phase 4 requires verifying this against the Hermes harness source before implementation).
4. Existing `agent_memory` turn-blob facts are left in place; optional cleanup is a Phase 5 stretch task.

## 7. Document Map

| File | Contents |
|---|---|
| `PRD.md` | This document — why, what, success criteria |
| `PRD-IMPROVEMENTS.md` | Plan amendments — Phase 0, spec bug fixes, retrieval cliff, verification |
| `PLAN.md` | Phase ordering, dependencies, rollout/rollback |
| `phase1_retrieval.md` | Truncation fix + hybrid FTS/vector search |
| `phase2_records.md` | Live episodic writes, typed extraction, reconciliation worker, provenance |
| `phase3_consolidation.md` | Topic tracks + profile doc |
| `phase4_navigation.md` | Opt-in memory tools for capable agents |
| `phase5_verification.md` | Measurement harness, rollout, rollback, cleanup |
