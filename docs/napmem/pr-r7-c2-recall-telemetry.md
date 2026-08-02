# Feature R7-C2: production recall telemetry

**Issue ID:** R7-C2
**Priority:** P2
**Branch:** `feat/recall-telemetry`
**Origin:** comparative review against `TencentCloud/TencentDB-Agent-Memory` (see `reviews/tencent_agent_memory_comparison.md`)

## Problem

SAGE measures retrieval quality **on demand, against a frozen set**:
`scripts/eval_retrieval.py` scores a golden query file and writes
`docs/napmem/baseline-retrieval.json` / `phase1-retrieval.json`. That proved Phase 1's
+50% hit@5 improvement and it is the right tool for "did this change help?"

It cannot answer "is retrieval quality drifting *right now*?" Nothing in production emits a
retrieval-quality signal, so these failure modes are all silent:

- an HNSW index that degrades as the corpus grows past what `ef_search` was tuned for
- a client that starts sending unnormalized embeddings (cosine distances quietly compress)
- a corpus that outgrows `top_k=5` — the answer exists but never makes the cut
- a `SAGE_HYBRID_SEARCH` flag flipped off during an incident and never flipped back
- an embedding model swap that shifts the whole distribution

All of them look identical from outside: the agent simply starts answering as if it forgot
things. Today the only detection is a human noticing.

Tencent runs `metric-tracking-recall.ts` continuously alongside four other metric backends.
The signal is worth copying; five backends are not.

## What this PR changes

| File | Change |
|---|---|
| `src/sage_mcp_server.py` | **New** `SAGE_RECALL_FLOOR` env knob (default `0.30`) |
| `src/sage_mcp_server.py` | **New** pure `_recall_signal()` — per-retrieval quality scalars |
| `src/sage_mcp_server.py` | **New** `_log_recall()` — one flat `key=value` line per retrieval |
| `src/sage_mcp_server.py` | `memory_search` / `memory_context` call `_log_recall` after the response is final |
| `scripts/report_recall.py` | **New** — stdlib-only log aggregator with `--json` and `--fail-over-empty-rate` |
| `tests/test_recall_telemetry.py` | **New** — 21 pure tests including an emitter↔parser round trip |

**Nothing about retrieval behaviour changes.** The telemetry is computed from the
already-assembled response list, after it is final. If any of this alters what a caller
receives, that is a bug — the tests assert the response shape is untouched.

## Design

### The emitted line

```
2026-08-02 11:04:17 INFO [a1b2c3] recall endpoint=context hybrid=1 returned=5 usable=4 top=0.7912 median=0.5140 empty=0
```

| Field | Meaning |
|---|---|
| `endpoint` | `search` or `context` — tracked separately, never pooled |
| `hybrid` | `1` when the FTS arm ran; the two arms have different distributions |
| `returned` | hits handed to the caller |
| `usable` | hits at/above `SAGE_RECALL_FLOOR`, **plus** all keyword-only hits |
| `top` | best score, or `na` when no hit carried one |
| `median` | median across scored hits only, or `na` |
| `empty` | `1` when nothing usable came back |

**Level is WARNING when `empty=1`, INFO otherwise.** That is the whole alerting story: an
operator can watch only WARNING and still catch every turn where the agent had no memory.

### Three decisions worth understanding

**Keyword-only hits count as usable but not as scores.** An FTS hit arrives with
`distance: None` and therefore no score — the same shape the Hermes client already treats as
"keep", because an exact-term match is evidence regardless of vector distance. Counting it as
`0.0` in the percentiles would drag the distribution down and manufacture a phantom regression
every time hybrid search worked well. So it counts in `usable`, and is excluded from
`top`/`median`.

**`na` is not `0.0`.** `na` means no hit carried a score. `0.0` means a real, terrible score.
Collapsing them would make "hybrid returned two exact matches" indistinguishable from
"the vector index returned garbage".

**Endpoint and arm are never pooled.** `/memory/context` fires on every agent turn;
`/memory/search` only when the model asks for it. Averaged together, a collapse in search
recall is masked by prefetch volume.

### Why log lines and not a metrics table

Ponytail ladder: this is high-volume, low-value-per-row data. One INSERT per retrieval on the
hot path buys SQL queryability that a 190-line stdlib script already provides by parsing the
stream.

**The ceiling is your log retention.** If you need history beyond what journald keeps, promote
the emitter to a table and add a policy to `schema/08_retention.sql`. The line format is stable
and the parser is separate, so that migration touches one function.

Flat `key=value` rather than JSON because it survives journald, `docker logs` and plain files
identically, and parses with one regex.

### The emitter and parser are pinned together

`TestRoundTrip` in `tests/test_recall_telemetry.py` emits a line through `_log_recall`, captures
it, and feeds it to `report_recall.parse`. A change to either side that breaks the other fails
in CI, rather than silently producing empty reports three weeks later.

## How to verify (junior dev)

### 1. Pure unit tests — no database, no server

```powershell
git checkout feat/recall-telemetry
$env:PYTHONPATH = "src"
python -m pytest tests/test_recall_telemetry.py -v
```

Expect **21 passed**. Every one is pure; none needs Postgres.

### 2. Confirm nothing regressed

```powershell
$env:PYTHONPATH = "src"
python -m pytest tests -q
```

Expect **139 passed, 25 skipped**. (If you see `ERROR ... tmp_path`, create the basetemp dir
and pass `--basetemp=.pytmp` — environment quirk, not a code failure.)

### 3. Prove the aggregator against a real emitted line

The test file contains sample lines in the correct format, so it doubles as a fixture:

```bash
python scripts/report_recall.py --json tests/test_recall_telemetry.py
```

You should get a JSON report with `context/hybrid` and `search/vector` groups.

### 4. Against a live server

```bash
# Issue a few retrievals, then aggregate the last hour
journalctl -u sage --since "1 hour ago" | python scripts/report_recall.py

# Expected table:
# group             queries   empty  usable     p50     p90
# ------------------------------------------------------------
# context/hybrid         42    7.1%    3.40   0.612   0.804
# search/vector           6    0.0%    4.00   0.559   0.702
```

Read it like this: `empty` is the headline. A rising `empty` or a falling `p50` over days is
the drift signal. A single high `empty` is usually just negative queries doing their job — the
golden set has pure negatives that *should* return nothing.

### 5. Wire the alert (optional)

```bash
# Cron: exit 2 if more than a quarter of retrievals came back empty
journalctl -u sage --since "1 hour ago" \
  | python scripts/report_recall.py --fail-over-empty-rate 0.25 \
  || echo "SAGE recall degraded" | mail -s "SAGE alert" you@example.com
```

### 6. Confirm it is observational

```bash
# Same query with telemetry logging at WARNING (INFO suppressed) and at INFO.
# The response bodies must be byte-identical.
SAGE_LOG_LEVEL=WARNING curl -sS ... > a.json
SAGE_LOG_LEVEL=INFO    curl -sS ... > b.json
diff a.json b.json && echo "observational: OK"
```

## Tuning

`SAGE_RECALL_FLOOR` (default `0.30`) mirrors `PREFETCH_SIMILARITY_FLOOR` in the Hermes client,
which was chosen by a golden-set sweep on 2026-07-19 (0.30 → hit@5 .794; 0.55 → .647). It is a
**separate knob on purpose**: raising it changes what gets *counted* as usable, never what gets
returned. If you change the client floor, change this to match or your telemetry will describe
a system you are not running.

## Rollback

Single commit. No schema change, no migration, no new dependency (`argparse`, `fileinput`, `re`,
`json`, `collections` are all stdlib). `git revert` removes the log lines; `scripts/report_recall.py`
becomes dead but harmless.

## Definition of done

- [ ] Every `/memory/search` and `/memory/context` retrieval emits one `recall ` line
- [ ] Empty results log at WARNING; non-empty at INFO
- [ ] Keyword-only hits count toward `usable`, not toward `top`/`median`
- [ ] `na` and `0.0` are distinguishable in both emitter and parser
- [ ] Response bodies are unchanged with telemetry on or off
- [ ] `report_recall.py` groups by endpoint **and** arm, never pooling them
- [ ] `--fail-over-empty-rate` exits 2 on breach, 0 otherwise
- [ ] Emitter↔parser round trip is asserted in CI
- [ ] All 21 tests pass with no database

## Follow-ups (not in this PR)

- `docs/context-assembly-spec` documents the line format in `OPERATIONS.md` and adds the
  drift-check to `RUNBOOK.md`.
- If retention becomes the binding constraint, promote to a `retrieval_metrics` table —
  the emitter is one function and the parser is already separate.
