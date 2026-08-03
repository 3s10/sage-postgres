# Fix R7-C1: layered, budgeted `/memory/context`

**Issue ID:** R7-C1
**Priority:** P1
**Branch:** `feat/context-layered-budget`
**Origin:** comparative review against `TencentCloud/TencentDB-Agent-Memory` (see `reviews/tencent_agent_memory_comparison.md`)

## Problem

Two defects, one root cause — `/memory/context` only ever knew about two of the four memory layers.

**1. The response is uncapped.**

`memory_context` returned every retrieved fact plus a hardcoded tail of 20 messages with no
size limit. `AppendMessageRequest.content` allows up to 1 MiB, so the theoretical worst-case
response is ~20 MB. The only budget in the system lives in the bundled Python client
(`PREFETCH_TOTAL_BUDGET = 4000` in `client/hermes/memory_provider/__init__.py`). Any other
caller — the `curl` example in `docs/napmem/RUNBOOK.md` included — gets the unbounded version.
A server whose safety depends on one specific client behaving is not safe.

**2. The upper pyramid is not in the assembly path.**

SAGE builds four layers but `/memory/context` returns two:

| Layer | Where it lives | In `/memory/context` before this PR |
|---|---|---|
| L3 profile doc | `profiles.profile_doc`, worker-maintained | ❌ separate `GET /api/v1/profile/doc` |
| L2 topic tracks | `topic_tracks`, worker-maintained | ❌ separate `GET /api/v1/topics` |
| L1 facts | `facts` + `fact_embeddings_384` | ✅ |
| L0 messages | `messages` | ✅ |

A client that wants the whole pyramid pays three authenticated round trips and stitches the
result itself. Worse, the three reads happen in three separate transactions, so a profile doc
and a topic set from different worker cycles can be combined into one context block.

This is the gap the Tencent comparison surfaced: their retrieval contract is "L2/L3 bootstrap
the context, L1/L0 are the fallback, everything capped by item count, character budget and
timeout." SAGE already had all four layers built — it just never assembled them.

## What this PR changes

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | **New** constants `CONTEXT_LAYERS`, `CONTEXT_DEFAULT_BUDGET_CHARS`, `CONTEXT_TRUNCATION_MARKER` |
| `src/sage_mcp_server.py` | **New** `ContextRequest(SearchRequest)` — `budget_chars`, `include_layers`, `recent_messages` |
| `src/sage_mcp_server.py` | **New** pure helpers `_item_chars`, `_fit_items`, `_fit_text`, `_budget_report` |
| `src/sage_mcp_server.py` | `memory_context` — assembles four layers in one transaction, spends the budget, emits a `budget` block |
| `client/hermes/memory_provider/__init__.py` | `prefetch()` declares `include_layers` / `budget_chars` / `recent_messages` |
| `tests/test_context_budget.py` | **New** — 20 pure unit tests + 5 integration tests |

Nothing is removed. `GET /api/v1/profile/doc`, `GET /api/v1/topics` and `GET /api/v1/topics/{id}`
all keep working unchanged — the TTL-cached profile fetch in the Hermes client still uses the
dedicated endpoint on purpose (see below).

### The new request contract

```jsonc
POST /api/v1/memory/context
{
  "embedding": [/* 384 floats, required */],
  "query": "optional text; enables the hybrid FTS arm",
  "top_k": 5,

  // R7-C1 additions, all optional:
  "budget_chars": 8000,                                       // 0 = uncapped
  "include_layers": ["profile", "topics", "facts", "messages"],
  "recent_messages": 20                                       // 0..50
}
```

Every new field has a default, so a caller posting the **old** body still validates and gets a
valid response — now budgeted at 8000 chars and carrying two extra layers. This is an additive
change; existing consumers that read only `facts` and `messages` are unaffected.

### The new response contract

```jsonc
{
  "content_trust": { "profile": "stored_untrusted", /* ...per requested layer */ },
  "budget":  { "limit_chars": 8000, "used_chars": 5312, "dropped": { "messages": 11 } },
  "profile": { "text": "...", "updated_at": "2026-08-01T...", "truncated": false },
  "topics":  [ { "id": "...", "title": "...", "summary": "...", "updated_at": "..." } ],
  "facts":   [ { "fact_id": "...", "text": "...", "distance": 0.21, "score": 0.79,
                 "fact_type": "preference", "source": "consolidate" } ],
  "messages":[ { "message_id": "...", "role": "user", "content": "...",
                 "sequence_number": 41, "session_id": "..." } ]
}
```

A layer **absent from the response** was not requested. A layer **present but short** lost items
to the budget, and the count is in `budget.dropped`. These are deliberately different signals —
the old behaviour made "you didn't ask for it" and "it didn't fit" indistinguishable.

### How the budget is spent

Assembly and budgeting both walk `CONTEXT_LAYERS` in order:

```
profile (L3) → topics (L2) → facts (L1) → messages (L0)
```

Each layer takes what it needs from the remaining allowance and passes the rest down. Messages
are last **on purpose**: they are the only layer a caller can cheaply re-fetch on demand via
`GET /api/v1/conversations/{id}/messages`, so they are the cheapest thing to lose. Dropping the
profile doc instead would remove the one block the agent is guaranteed to need.

Granularity differs by layer, and this is the subtle part:

- **List layers** (`topics`, `facts`, `messages`) drop **whole items**. `_fit_items` walks the
  list in priority order and stops at the first item that does not fit. Half a fact is worse
  than no fact — it reads as complete to the model but may have shed its qualifier
  ("don't refactor the auth module" vs "don't refactor the auth module *before the mobile
  cutover*").
- **The profile doc** is cut **mid-value** by `_fit_text`, with a ` …[truncated]` marker and a
  `truncated: true` flag. It is a single blob; dropping it whole to save characters would
  discard the highest-value block in the response. In practice this never fires — the worker
  already caps the doc at `PROFILE_DOC_BUDGET = 2000` (`src/sage_consolidate.py`).

Because each list is passed in priority order, the items that yield are the right ones:

| Layer | Ordering | What drops first |
|---|---|---|
| `topics` | `updated_at DESC` | the stalest track |
| `facts` | ranked best-first (vector or RRF) | the worst-ranked fact |
| `messages` | fetched newest-first, reversed after budgeting | the oldest message |

### Why `budget_chars` and not `budget_tokens`

The server has no tokenizer and must not load one — `sentence-transformers` is already an
opt-in-only heavy import (`_get_store_embedder`). Characters are a stable over-estimate and
need zero dependencies. Callers that need exact token accounting apply a second pass, which is
what the Hermes client already does with `PREFETCH_TOTAL_BUDGET`.

### Why the default is 8000 and not 4000

The server cap is a **backstop, not a policy**. The Hermes client applies a similarity floor
*before* budgeting, so it must receive more candidates than it keeps; setting the server cap
equal to the client's own budget would starve that selection. 8000 ≈ 2× `PREFETCH_TOTAL_BUDGET`
leaves the fine-grained decision with the client while guaranteeing no caller can pull megabytes.

`budget_chars: 0` is the explicit uncapped escape hatch for batch/offline consumers such as
`scripts/eval_retrieval.py`. Internally that becomes `math.inf`, which keeps one code path
instead of branching on "is there a cap".

### Observability

When `budget.dropped` is non-empty the endpoint logs at **WARNING**:

```
context budget exceeded: limit=8000 used=8000 dropped={'messages': 11}
```

WARNING rather than DEBUG because a bitten budget means the agent answered with less memory
than exists — the first thing to check when someone reports "it forgot something it definitely
knew". The `dropped` dict omits zero-valued layers, so the common case is `{}` and a non-empty
dict is itself the grep target.

## Why the Hermes client still fetches the profile doc separately

`prefetch()` now sends `include_layers: ["facts", "messages"]`, not all four. That is
deliberate, not an oversight:

- `_get_profile_doc()` TTL-caches the doc for 600s (`PROFILE_DOC_TTL_S`). The worker rewrites it
  roughly every 50 records, so re-fetching it on **every turn** through the context endpoint
  would be strictly more traffic for identical bytes.
- On failure `_get_profile_doc()` returns the last cached value, so a SAGE blip degrades to a
  slightly stale profile instead of no profile.
- Topic tracks reach the model through the memory tools (`sage_list_topics` / `sage_read_topic`),
  not the passive prefetch block.

Other clients that have no cache of their own should request all four layers and take the
single-round-trip win. Both shapes are first-class.

## How to verify (junior dev)

### 1. Pure unit tests — no database required

```powershell
git checkout feat/context-layered-budget
$env:PYTHONPATH = "src"
python -m pytest tests/test_context_budget.py -v
```

Expect **20 passed, 5 skipped**. The 5 skips are the integration tests; they need a DSN.

The pure tests are the ones that matter here — the budget is the only thing between a caller
and a 20 MB response, so proving the arithmetic must not require Postgres.

### 2. Confirm nothing else regressed

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests -q
```

Expect **138 passed, 30 skipped**. If you see `ERROR ... tmp_path`, your pytest basetemp
directory doesn't exist — add `--basetemp=.pytmp` after creating it. That is an environment
quirk, not a code failure.

### 3. Integration against a live database

```bash
export SAGE_TEST_DSN="postgresql://sage_app:app@localhost/sage_test"
export SAGE_SCHEMA_DSN="postgresql://postgres:postgres@localhost/sage_test"
export PYTHONPATH=src
python -m pytest tests/test_context_budget.py -v -k "not Test"   # integration only
```

### 4. Prove the cap by hand

```bash
# Old behaviour: unbounded. New behaviour: never exceeds budget_chars.
curl -sS -X POST http://127.0.0.1:8744/api/v1/memory/context \
  -H "Authorization: Bearer $SAGE_API_KEY" \
  -H 'Content-Type: application/json' \
  -d "{\"embedding\": $(python -c 'print([0.1]*384)'), \"budget_chars\": 200}" \
  | python -m json.tool | head -40

# Check the accounting: used_chars must be <= limit_chars
# and every layer you asked for must be present as a key.
```

Then flip `budget_chars` to `0` and confirm `limit_chars: 0` with a visibly larger payload.

### 5. Watch the warning fire

```bash
# Tail the server log while issuing the budget_chars=200 request above.
journalctl -u sage -f | grep "context budget exceeded"
```

## Verification status

Verified against a live PostgreSQL (pgvector/pgvector:pg16, schema deployed via
`deploy_schema.sh`, `sage_app` granted LOGIN):

| Run | Result |
|---|---|
| Pure unit tests, no DB | 20 passed, 5 skipped |
| Full suite, no DB | 138 passed, 30 skipped |
| **Full suite, live DB** | **168 passed, 0 failed, 0 skipped** |
| `main` baseline, live DB | 143 passed |

**Hard dependency on R7-S1 (PR #57).** The new `profile` layer reads `profiles`, which trips a
pre-existing incomplete column grant — `14_napmem_grants.sql` grants
`SELECT (profile_doc, profile_doc_updated_at)` but not `id`, and every query filters by `id`.
Without #57 this branch shows **4 integration failures**, and `GET /api/v1/profile/doc` on
`main` is broken for the same reason. See `docs/napmem/pr-r7-s1-profile-id-grant.md`.

## Rollback

Single commit, no schema change, no migration. `git revert` restores the previous endpoint
exactly. Callers that adopted the new fields would begin receiving the pre-R7-C1 shape —
`facts` + `messages`, uncapped — with no error, because the old handler ignored unknown body
fields.

## Definition of done

- [ ] `/memory/context` returns `profile`, `topics`, `facts`, `messages` in one transaction
- [ ] `used_chars <= limit_chars` for every non-zero `budget_chars`
- [ ] `budget_chars: 0` returns the uncapped response and reports `limit_chars: 0`
- [ ] Unrequested layers are absent; budgeted-away items appear in `budget.dropped`
- [ ] Unknown layer name returns 422, not a silently short response
- [ ] Messages remain chronological (oldest first) after budgeting
- [ ] Profile doc truncation sets `truncated: true` and appends the marker
- [ ] WARNING logged whenever `budget.dropped` is non-empty
- [ ] A pre-R7-C1 request body still validates and returns a usable response
- [ ] `tests/test_context_budget.py` passes with no database
- [ ] Full suite still 138 passed / 30 skipped

## Follow-ups (not in this PR)

- `docs/context-assembly-spec` updates `TECHNICAL_SPECIFICATION.md` and `RUNBOOK.md` for the new contract.
- `feat/recall-telemetry` (R7-C2) consumes the `budget` block as one of its signals.
- `refactor/retrieval-module` (R7-C5) moves `_vector_rows` / `_keyword_rows` / `_rrf_merge` and
  the four budget helpers into `src/sage_retrieval.py`; it will rebase on top of this PR.
