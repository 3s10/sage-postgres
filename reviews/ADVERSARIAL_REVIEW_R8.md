# Adversarial Review R8 — SAGE PostgreSQL @ `78119cb`

**Date:** 2026-08-03 (review) · **Status:** **MERGED** 2026-08-04 (`main` @ `fa57fb5`)  
**Repo:** `3s10/sage-postgres`  
**Scope:** Full codebase + Hermes MemoryProvider integration  
**Methods:** jCodemunch index, security audit subagent, code health metrics

> **Follow-on:** R9 council backlog addressed in PR #69 (embeddings/XFF) and R9 backlog PR (atomic rate limits, context assembly). See [`docs/napmem/FIX_PLAN_R9.md`](../docs/napmem/FIX_PLAN_R9.md).

## Verdict (historical)

**REQUEST CHANGES** — at review time. All R8 code PRs (#59–#68) and R9 P0 items are now on `main`.

---

## Executive summary (updated)

| Axis | Grade | Notes |
|---|---|---|
| Security | A− | R8 guards + R9 embedding/XFF hardening on `main` |
| Simplicity | B+ | `sage_inspect`, `sage_config`, `sage_embeddings`, `sage_context` extracted |
| Hermes plugin | **Ready** | `SagePostgresMemoryProvider` implements full contract |
| Documentation | A | R8 junior guides + OPERATIONS updates |

---

## Findings (severity-ranked)

### High — fixed (R8 train + R9)

| ID | Finding | Resolution |
|---|---|---|
| R8-S1 | Production guards | #59, `sage_config.py` |
| R8-S2 | Zero embeddings on store | #61, `sage_embeddings.py` (R9) |
| R8-R1 | Message SQL tenant scope | #60 |
| R8-H1 | Hermes client hardening | #63 |
| R8-S3 | API key lifecycle | #64 IoC CLI `sage_admin.py` |
| R8-S4 | Shared rate limits | #65 Postgres backend; R9 atomic admit |
| R8-S5 | Skills S0 baseline | #66 runner + rubric (scores pending) |

### Medium — status

| Finding | Status |
|---|---|
| Embedding verify disabled in prod | **Fixed** (R8-S1) |
| Prompt injection via stored memory | Mitigated (`stored_untrusted` + banners); skills → Phase S |
| `verify_api_key` hash in app memory | Documented ceiling (R3-S3) |
| Attachment PII scan 64 KiB bound | Accepted; see OPERATIONS |
| XFF spoofing | **Fixed** R9 rightmost hop + nginx docs |
| `memory_context` complexity | **Reduced** R9 `sage_context.assemble_context_payload` |

### Positive observations

- FORCE RLS on all tenant tables; `sage_app` without BYPASSRLS
- Parameterized queries; fact_type enum + DB CHECK
- Argon2id + decoy hash on prefix miss
- PII default `reject`; untrusted framing on context layers
- Gate suite `tests/run_all_gates.py` + tenant isolation tests
- Hermes contract verifier `scripts/verify_hermes_memory_contract.py`

---

## Hermes direct plugin assessment

**Can run today:** Yes.

```
memory.provider: sage-postgres
  → client/hermes/memory_provider/__init__.py
  → SagePostgresMemoryProvider(MemoryProvider)
```

Required client deps: `sentence-transformers`, Hermes `agent.memory_provider` base.

**Not required for basic plugin:** MCP HTTP server tools, sage-memory CLI, consolidation worker
(worker needed for L2/L3 rollup but L0 turn sync works without it).

**Further development recommended (not blocking):**

1. Procedural memory / skills (`docs/skills/PRD.md`) — S0 baseline landed; live scores pending
2. ~~API key lifecycle~~ → IoC CLI `scripts/sage_admin.py` (#64)
3. ~~Split inspect/HTML~~ → `sage_inspect.py` (#67)
4. ~~Production guards module~~ → `sage_config.py` (#68)
5. ~~Embedding boundaries~~ → `sage_embeddings.py` (#69)

---

## Refactoring plan — completed / continued in R9

| Step | Change | Status |
|---|---|---|
| 1 | Extract `sage_inspect.py` | **Done** #67 |
| 2 | Move production guards to `sage_config.py` | **Done** #68 |
| 3 | Keep `sage_retrieval.py` pattern | Done R7-C5 |
| 4 | Do not split consolidate until skills land | Still deferred |
| 5 | `sage_embeddings.py` + `sage_context.py` assembly | **Done** R9 #69 + backlog |

---

## Fix train

See [`docs/napmem/FIX_PLAN_R8.md`](../docs/napmem/FIX_PLAN_R8.md).

**Production bar unchanged:** `tests/run_all_gates.py --require-live` exits 0 on deployment server.
