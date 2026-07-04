# Applying AutoMem to SAGE — a learned-memory harness for a local-first agent

**Date:** 2026-07-04
**Sources:** AutoMem paper (arXiv 2607.01224v1) + project page (autolearnmem.github.io),
read 2026-07-04; SAGE code at HEAD (`src/sage_mcp_server.py`, `schema/*.sql`).
**Goal:** turn SAGE from a passive memory *store* into an actively *managed* memory,
using AutoMem's method, and run the whole loop locally on the ~96 GB (AMD Instinct
MI-series / ROCm) box that also hosts PostgreSQL.

---

## 1. The one idea to take from AutoMem

AutoMem's result: a **32B open model** matched frontier proprietary models
(Claude Opus 4.5) on long-horizon tasks — not by scaling the model, but by treating
**memory management as an independently learnable skill** ("metamemory"). The 32B
even beat the 72B under standard context management. *Memory quality beat model scale.*

That is the headline for your hardware plan: **on 96 GB you do not need to cram the
biggest model you can fit. You get more by spending VRAM on a good memory harness —
a reranker, a memory-specialist adapter, a stronger embedder — around a solid 32B,
than on a barely-quantized 70B with a naive memory loop.**

AutoMem delivers this with four moving parts. SAGE already has the substrate for
three of them; the fourth is the work.

| AutoMem part | What it is | SAGE today |
|---|---|---|
| **Memory-as-substrate** | files + SEARCH/APPEND/UPSERT_MAP ops in the agent's action space | **Stronger already:** typed facts + pgvector HNSW, episodic conversations, graph, RLS, dedup, feedback |
| **Inner loop (LOG/PLAN)** | per-step: decide what to record; search before acting | Endpoints exist (`/memory/store`, `/memory/context`) — but no *disciplined loop or prompts* around them |
| **Outer loop #1 (scaffold opt.)** | a meta-LLM reviews full traces, revises prompts/schema/vocab, gated by a metric | **Missing.** You have the trace substrate (episodic store) + a bench script, not the loop |
| **Outer loop #2 (memory specialist)** | LoRA-finetune a dedicated memory model; freeze the reasoning model | **Missing.** This is where the 96 GB box earns its keep |

---

## 2. Map AutoMem's vocabulary onto SAGE's real API

The agent's "memory action space" = SAGE's REST surface. Define these as the agent's
tools (the *scaffold's* action vocabulary):

| AutoMem op | SAGE endpoint (`src/sage_mcp_server.py`) | Notes |
|---|---|---|
| `SEARCH` | `POST /api/v1/memory/search` (`:573`) | semantic kNN over `fact_embeddings_384` |
| PLAN context read | `POST /api/v1/memory/context` (`:780`) | facts + last-20 messages; the "what do I know" call |
| `APPEND` / `WRITE` | `POST /api/v1/memory/store` (`:616`) | already upserts on `text_hash` (exact dedup) |
| `UPSERT_MAP` (dedup) | `store` ON CONFLICT (`:639`) + graph `nodes.source_id` upsert | exact-match only today — see gap G-1 |
| status/strategy files | graph `nodes`/`edges` (`02_graph.sql`) + pinned facts | the "always-visible working set" |
| reward signal | `POST /api/v1/memory/feedback` (`:869`) + `feedback` table | write-only today — see gap G-4 |
| trace substrate | `messages` incl. `tool_calls JSONB` (`04_episodic.sql:28`) | log every memory op here — see gap G-2 |

**Key point:** SAGE's `messages.tool_calls` column already lets you record memory
operations *in the same trace as the conversation*. That is precisely AutoMem's
"memory decisions are fully observable and traceable." Use it — it makes the outer
loops possible.

---

## 3. Close these gaps first (this is the harness)

Ordered by leverage. Each is concrete and small; together they are the scaffold
AutoMem's outer loops need something to optimize.

### G-1 (highest leverage) — Semantic dedup + consolidation, not just `text_hash`
`store` (`:630`) dedups only on `sha256(lower(text))`. AutoMem's single most-cited
failure was **append-only files accumulating near-duplicates**; their fix was
keyed `UPSERT_MAP`. Your exact-hash dedup misses "user prefers dark mode" vs "the
user likes dark mode." Add:
- **Write-time near-dup check:** before insert, kNN the incoming embedding; if the
  top match is within a cosine threshold (e.g. `distance < 0.10`), *update* that fact
  (bump `confidence`, merge `metadata`, refresh `updated_at`) instead of inserting.
- **A consolidation job** (nightly, per-profile, RLS-scoped like `prune_expired_facts()`
  in `08_retention.sql`): cluster near-duplicate facts and summarize each cluster into
  one canonical fact via the local LLM. This is the DB analog of AutoMem's
  append→keyed-upsert schema evolution, and the main defense against unbounded growth.

### G-2 — Trace every memory op as a `tool_call` message
Make the harness write one `messages` row (role `tool`, `tool_name` = `memory.search`
/ `memory.store`, `tool_calls` = args+result) for each op. Without complete traces the
outer loops are blind. You already have the column; you need the discipline.

### G-3 — Rerank + threshold retrieved context (retrieval quality)
`context` (`:804`) returns the top-k by raw HNSW distance and hands *all* of them to
the model. Two cheap, high-impact upgrades:
- **Score floor:** drop facts below a `_similarity_score` threshold before they enter
  context (weak matches are noise that pushes out real signal — the same
  sub-threshold-context bug pattern seen in other memory systems).
- **Cross-encoder reranker:** kNN over-fetch (top 50) → rerank with a local
  reranker → keep top 8. This is the highest retrieval-quality-per-VRAM buy on the box
  (a reranker is 2–4 GB and routinely beats a much bigger retriever).

### G-4 — Close the feedback loop (salience / decay = the reward signal)
`feedback` is written (`:882`) but never read. Wire it in:
- A job maps `feedback.rating` + retrieval-access recency → `facts.confidence`
  (reinforce facts that led to good answers; decay stale, never-retrieved ones).
- Feed `confidence` into ranking (blend with similarity). This turns SAGE's existing
  `confidence`/`expires_at`/`feedback` columns into AutoMem's "consult-before-write,
  keep-what-works" discipline — and it is the labeled signal that Loop #2 trains on.

### G-5 — Consider a stronger embedder (the retrieval-quality floor)
SAGE stores **384-dim all-MiniLM-L6-v2** vectors (`03_semantic.sql:26`). That is a
small, dated retriever, and it is the ceiling on every search. With 96 GB you can
afford a much stronger embedder (e.g. a 1024-dim BGE/Qwen-embedding model) at
negligible cost. This is a **schema decision**, not a drop-in: add a
`fact_embeddings_1024` table alongside the 384 one, dual-write during migration,
re-embed the corpus, cut `search`/`context` over, then retire the 384 table. Do this
before Loop #2 — training a memory specialist on weak retrieval bakes in the ceiling.

---

## 4. The two loops, concretely on SAGE

### Loop #1 — Scaffold optimization (do this manually first, automate later)
The "scaffold" = the memory tool definitions + the LOG/PLAN prompts + the `fact_type`
taxonomy (`03_semantic.sql:8`) + retrieval params (`top_k`, HNSW `ef_search` via
`_tune_hnsw_ef_search`, dedup/score thresholds) + hint generation.

Procedure (AutoMem's "code reviewer with execution logs in hand"):
1. Run N episodes; every memory op is traced (G-2).
2. A meta-LLM (your strongest model — local 32B works, or a frontier model offline for
   this design-time step) reviews **full traces + feedback**, not scalar scores, and
   proposes diffs: prompt wording, new/removed `fact_type`s, threshold changes,
   "always search before store" rules, auto-generated status facts.
3. **Gate on a metric** (§5). Accept a scaffold change only if retrieval/task metrics
   improve on a fixed eval set. This gating is what makes it converge instead of drift.

### Loop #2 — Memory specialist (where the 96 GB box matters)
After the scaffold stabilizes, train a **dedicated memory model**, keep the reasoning
model frozen:
1. **Curate SFT data from your own good traces:** select memory ops (from `messages`/
   `tool_calls`) whose retrieved fact led to a positive `feedback` rating or task
   success. AutoMem's datasets were tiny (444–1597 examples) — you are *filtering*
   good behavior, not generating it.
2. **LoRA-finetune** a memory specialist on those examples: the model that decides
   *what to store* (LOG) and *what to search / how to rerank* (consultation).
3. **Two-model inference** (§6): specialist handles memory reasoning → frozen reasoning
   model commits the actual answer/action.

Expected shape of the win (from the paper): scaffold alone bought 1.9–3.7×; the
specialist added a further increment and the writes-to-searches ratio dropped 54–72%
(it learns "consult before write"). For SAGE that means fewer redundant facts, tighter
context, and better answers — the local-performance goal.

---

## 5. The gating metric — extend `scripts/bench_memory.py`
AutoMem gates every change on "measured progression on fixed seeds." Your analog:
- Build a **fixed eval set** per profile: `(query, ideal fact_id(s))` pairs. Mine the
  first version straight from the `feedback` table (`query` + the fact that satisfied it).
- Metrics: **recall@k, MRR, nDCG** for retrieval; and, end-to-end, task-success on a
  held-out set of real requests.
- `scripts/bench_memory.py` already exists as a latency bench — extend it into this
  *quality* gate. No scaffold or specialist change ships unless recall@k / task-success
  is non-inferior. This one harness is what separates "principled" from "vibes."

Note the honest adaptation: AutoMem's "progression" is a game score; yours is retrieval
quality + downstream task success. The *method* (trace → diagnose → gated change)
transfers cleanly; the *metric* is yours to define, and the feedback table is the seed.

---

## 6. Running it on the 96 GB MI / ROCm box

The paper's two-model split (memory specialist + frozen reasoning model) plus your
embedder and reranker **all fit locally**, which removes the network hop from the tight
per-turn LOG/PLAN loop — the biggest latency win available.

**Stack:** ROCm + **vLLM** (ROCm-supported) with **multi-LoRA serving** — one base model
serves the reasoning path *and* the memory-specialist LoRA adapter simultaneously, hot-
swappable, so the specialist costs ~an adapter, not a second full model. Embedder +
reranker run as small always-resident services. PostgreSQL/pgvector on the same host is
cheap (HNSW is CPU/RAM, not VRAM).

**A sane 96 GB budget (illustrative — tune to your exact cards/quant):**

| Component | Role | Rough VRAM |
|---|---|---|
| Reasoning model — 32B (FP8/4-bit) | commits answers/actions (frozen) | ~20–35 GB |
| Memory-specialist **LoRA adapter** on the same 32B base (vLLM multi-LoRA) | LOG + retrieval consultation | ~0.5–2 GB |
| Cross-encoder reranker (e.g. bge-reranker-v2) | G-3 rerank stage | ~2–4 GB |
| Embedder (match SAGE, or the G-5 upgrade) | write + query embeddings | <1–3 GB |
| KV cache / batching headroom | long context + concurrency | remainder (~30–40 GB) |

Design consequences:
- **Prefer the 32B + strong harness over a 70B + naive memory.** The paper is explicit
  that memory quality beat scale here; your VRAM is better spent on reranker + specialist
  + headroom than on raw parameters.
- **Keep the specialist as a LoRA on the *same* base** so it's near-free to serve and the
  two-model routing is one engine, not two.
- **If you adopt G-5** (stronger embedder), the embedder can grow into the headroom; it
  pays back on every single query.
- **Local-only means the whole loop is private** — which aligns with SAGE's own governance
  model (`docs/DATA_GOVERNANCE.md`): sensitive-profile memory work never needs a cloud
  model. That's a governance win, not just a latency one.

---

## 7. Rollout sequence (each phase shippable and measurable)

0. **Instrument.** Trace every memory op as a `tool_call` message (G-2). Build v1 of the
   eval set from `feedback` (§5). *Now you can measure anything.*
1. **Scaffold, by hand.** Define the memory tool vocabulary + LOG/PLAN prompts +
   consult-before-write rule; add G-3 (rerank + threshold) and G-1 (semantic dedup).
   Gate on the benchmark. This alone should be most of AutoMem's 1.9–3.7×.
2. **Two-model serving.** Stand up vLLM multi-LoRA on the MI box: reasoning base +
   a *prompt-only* "specialist" (no training yet). Confirm latency + the local loop.
3. **Train the specialist.** Curate SFT from feedback-positive traces (Loop #2),
   LoRA-finetune, A/B on the benchmark, ship only if non-inferior.
4. **Automate Loop #1.** A scheduled meta-LLM job reviews recent traces + feedback,
   proposes scaffold diffs, runs them behind the benchmark gate, opens a PR for the
   ones that pass. (SAGE already runs agents on a schedule — this is one more.)
5. **Consolidation + decay in production** (G-1 job + G-4 feedback→confidence), so
   memory stays small, salient, and self-cleaning.

---

## 8. What NOT to copy from AutoMem
- **Its exact file schema / game action vocabulary** — you have a typed DB; don't
  reimplement flat files. SAGE's substrate is strictly better.
- **Its metric** — game progression doesn't apply; use retrieval + task success (§5).
- **Training before the scaffold + embedder are good** — the paper is emphatic that
  scaffold optimization sets the ceiling; a specialist trained on weak retrieval (G-5)
  or an undisciplined scaffold just memorizes noise. Order matters: G-1/G-2/G-3/G-5 →
  scaffold → specialist.

---

### Bottom line
SAGE is already the memory substrate; AutoMem tells you the substrate isn't the point —
the *learned management* around it is. Build the harness (trace → gate → scaffold →
specialist) on top of SAGE's existing endpoints, spend the 96 GB on retrieval quality
and a co-located two-model loop rather than raw parameters, and you can land a
fully-local agent whose memory competence — per the paper — competes with frontier
systems it never has to call.
