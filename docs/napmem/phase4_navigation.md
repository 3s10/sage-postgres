# Phase 4 — Opt-In Navigation Tools

**Goal:** let agents running *capable* models actively navigate the memory pyramid (the paper's core idea) — without imposing a single extra LLM call on the small-model agents that make up most of the fleet.
**Files touched:** `client/hermes/memory_provider/__init__.py` only. Every server endpoint needed already exists after Phases 1–3.
**Depends on:** Phases 2–3 (there must be typed records, tracks, and a profile to navigate).
**Ships dark:** `SAGE_TOOL_TIER=off` is the default. Nothing changes for any agent until someone edits that agent's `~/.hermes/sage.env`.

---

## Why gating is the whole design (read before implementing)

The paper's numbers, one more time, because they decide this phase's shape:

| Configuration | Avg. score |
|---|---|
| Tools + RL-trained 9B | 62.7 |
| Passive retrieval (no tools) | 54.1 |
| Tools + **untrained** 9B | **48.4** |

An untrained small model with memory tools is *worse* than no tools at all: it navigates badly, burns 4 calls where 2 suffice (3.97 vs 2.15 avg), and calls memory on 34.5% of tasks that don't need it. We can't train. So tools are only ever enabled for agents backed by models in the "big enough to navigate zero-shot" class (the paper's 122B/397B results) — in practice: frontier API models or the largest local models, chosen per agent by a human, never by default.

**Prefetch always runs regardless of tier.** Tools are an escalation path on top of the passive floor, not a replacement. In the common case (prefetched context suffices) a tool-enabled agent spends exactly 0 extra calls.

---

## Task 4.1 — Confirm Phase 0 Hermes contract still holds

Phase 0 runs `scripts/verify_hermes_memory_contract.py`. Re-run before Phase 4 merge and confirm dispatch method name matches implementation below.

PRD assumption #3: the Hermes `MemoryProvider` interface supports tools. `get_tool_schemas` exists and returns `[]` today — verify how the harness dispatches tool calls back to the provider before implementing `execute_tool`.

Steps:
1. Open the Hermes harness source (Windows instance: `%LOCALAPPDATA%\hermes`; the `MemoryProvider` base class the plugin imports — see the `from ... import MemoryProvider` line at the top of `client/hermes/memory_provider/__init__.py`).
2. Find how the harness routes a model's tool call whose name matches a provider schema. Expected: a method like `execute_tool(name, arguments) -> str` on the provider, or a callback in `register(ctx)`. Whatever it is, write it down in this doc's margin and match it exactly.
3. If the harness does NOT dispatch provider tools: **stop this phase** and file the gap against the Hermes repo instead. Do not build a parallel dispatch mechanism inside SAGE's plugin — that's the harness's job.

Everything below assumes the contract is `handle_tool_call(self, name: str, arguments: dict) -> str` (verified Phase 0 on Hermes agent — see `baseline.md`). Adjust only if Phase 0 re-check finds a different name.

---

## Task 4.2 — Tool schemas, gated

### Config
- `~/.hermes/sage.env` gains `SAGE_TOOL_TIER=off|full` (read via the existing `_load_env`; default `"off"` when absent).
- Add `self._tool_tier = cfg.get("SAGE_TOOL_TIER", "off")` in `__init__`/`initialize`.

### `get_tool_schemas` (replaces the `return []` stub)

```python
def get_tool_schemas(self) -> List[Dict[str, Any]]:
    if self._tool_tier != "full":
        return []
    return SAGE_TOOL_SCHEMAS
```

`SAGE_TOOL_SCHEMAS` — module-level constant, four OpenAI-style function schemas. The **descriptions are the policy** (there's no RL; the prompt does the calibrating), so write them exactly as specced:

1. **`sage_search_memory`** — params: `query: string` (required), `fact_type: string enum [fact,event,preference,instruction,concept,document,agent_memory,user_profile,evidence]` (optional).
   Description: *"Search long-term memory records. Use ONLY when the auto-injected memory context is insufficient to answer. Returns up to 5 records with ids."*
2. **`sage_get_messages`** — params: `conversation_id: string` (optional), `limit: integer <= 20` (optional, default 10).
   Description: *"Fetch raw conversation history — the highest-fidelity evidence. Use to verify a memory record's exact wording or recover detail a record summarized away."*
3. **`sage_list_topics`** — no params.
   Description: *"List topic tracks: evolving summaries of the user's recurring topics and projects. Use when a question spans multiple sessions or when record search returns noise."*
4. **`sage_read_topic`** — params: `topic_id: string` (required).
   Description: *"Read one topic track's full narrative and its supporting record ids."*

Deliberate omissions (YAGNI until Phase 5 data argues otherwise):
- No `get_record_by_id` — search returns full record text already (no 200-char truncation anywhere anymore).
- No profile tool — the profile doc is already injected every turn.
- No write/delete tools — memory writing stays the consolidation worker's job. An agent that can delete memories is a footgun with no paper evidence of benefit.

### `system_prompt_block` addition (tier=full only)
Append: *"Memory tools are available… Use at most **2** memory tool calls per answer."*

**Hard cap:** enforce max **2 memory tool calls per agent turn** in client `handle_tool_call` dispatch (count per turn, reset each turn). Do not rely on prompt alone.

> **Implementation status @ `bc3c2d5`:** tools ship dark and dispatch works, but the hard cap is **not yet implemented** — `system_prompt_block` currently says 4 calls and `handle_tool_call` has no counter. Fix: `FIX_PLAN.md` F-I3 before setting `SAGE_TOOL_TIER=full`.

---

## Task 4.3 — Tool dispatch

```python
def execute_tool(self, name: str, arguments: dict) -> str:   # name/signature per Task 4.1 findings
```
Block-by-block:
1. Map `name` → handler via a dict `self._tool_handlers` built in `__init__`. Unknown name → return `'{"error":"unknown tool"}'` (string, never an exception — a tool crash must not kill the turn).
2. Each handler is ~10 lines, wraps its HTTP call in the same try/except-log-degrade pattern as `prefetch`, and returns **compact JSON strings** (the model reads these; whitespace is wasted tokens):
   - `_tool_search_memory(args)` → embed `args["query"]` locally, POST `/api/v1/memory/search` with query+embedding+`fact_type` if given, top_k=5. Return `{"results":[{"fact_id","fact_type","text","score"}]}`.
   - `_tool_get_messages(args)` → GET `/api/v1/conversations/{id}/messages?limit=N` if `conversation_id` given; else fall back to POST `/api/v1/memory/context` and return only its `messages` array (global recency). Return `{"messages":[{"role","content","created_at"}]}`.
   - `_tool_list_topics(args)` → GET `/api/v1/topics`, pass through `{"topics":[...]}`.
   - `_tool_read_topic(args)` → GET `/api/v1/topics/{topic_id}`, return `{"title","narrative","record_ids"}`.
3. Every handler validates its required args first; missing → `'{"error":"missing required argument: X"}'`.

---

## Tests

Provider unit tests (mock `_request`):
- Tier off → `get_tool_schemas() == []` and (if the harness contract allows) dispatch refuses.
- Tier full → 4 schemas, all `name`s unique, all match `^sage_`.
- Each handler: happy path shape; HTTP failure → `{"error": ...}` JSON string, no exception.
- Unknown tool name → error JSON.

## Acceptance
1. Enable `SAGE_TOOL_TIER=full` on ONE agent backed by a frontier/large model. Ask it a cross-session question whose answer is not in prefetched context → it should reach the answer via tools (log the trajectory).
2. Ask it 10 questions that need no memory (math, code, general knowledge) → **0 memory tool calls** expected; >2/10 spurious calls = fail, revisit tool descriptions before wider rollout.
3. Confirm a small-model agent with tier unset shows zero behavior change (its provider still returns `[]`).

## Rollback
`SAGE_TOOL_TIER=off` (or delete the line). Instant, per-agent, no deploy.
