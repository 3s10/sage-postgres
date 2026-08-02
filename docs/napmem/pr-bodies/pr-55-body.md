## Summary

Documentation only. Brings `TECHNICAL_SPECIFICATION.md`, `OPERATIONS.md` and `RUNBOOK.md` in line with the R7 changes, and fixes endpoint-table drift that predates them.

**Merge after #49–#53**, since it documents behaviour those PRs introduce.

## Problem

Two things.

**1. The endpoint table was already stale.** `docs/TECHNICAL_SPECIFICATION.md` lists 13 endpoints. The server has shipped `GET /api/v1/profile/doc`, `GET /api/v1/topics`, `GET /api/v1/topics/{id}`, `POST /api/v1/conversations/ensure` and `GET /api/v1/stats` since Phase 3 — none of them documented. Anyone building a non-Python client from this table would have concluded the upper pyramid isn't reachable over HTTP.

**2. R7 adds behaviour an operator can't discover from code.** A `budget.dropped` block, a WARNING log line with a specific grammar, a new HTML endpoint that browsers can't reach by typing a URL, and a new env knob that must be kept in sync with a client-side constant.

## What this changes

### `docs/TECHNICAL_SPECIFICATION.md`

- Endpoint table corrected — adds the five undocumented routes plus `/api/v1/inspect`
- **New "Context Assembly" section**: full request/response contract for `/memory/context`, a field table with types and defaults, and the budget mechanics — why messages yield first, why list layers drop whole items while the profile doc truncates mid-value, why characters and not tokens
- States the one thing readers get wrong: **an absent layer was not requested; a short layer lost items to the budget**, and `budget.dropped` is how you tell them apart

### `docs/OPERATIONS.md`

- **New "Recall telemetry" section** under Monitoring — line format, field-by-field meaning, the WARNING-vs-INFO split, `report_recall.py` usage with sample output, a cron alerting recipe, and the stated ceiling (log retention, with the upgrade path)
- **New "Memory inspector" section** — including *why* access isn't a `?key=` parameter and the localhost-only nginx snippet
- **New runbook entry: "It forgot something it definitely knew"** — the most common memory complaint, and usually *not* a retrieval failure. Four ordered checks: superseded? budgeted out? actually missed? worker stalled? Each with the command to run.
- Existing "Search returns empty" entry gains the systemic-vs-single-query distinction

### `docs/napmem/RUNBOOK.md`

- `SAGE_RECALL_FLOOR` added to the flags table, marked observational-only
- **New "Step 9 — Post-R7 verification"** — one copy-pasteable block, one check per PR, with expected output and the first thing to check when C1 fails

## Files changed

| File | Change |
|---|---|
| `docs/TECHNICAL_SPECIFICATION.md` | Endpoint table + new Context Assembly section |
| `docs/OPERATIONS.md` | Recall telemetry, memory inspector, "it forgot" runbook |
| `docs/napmem/RUNBOOK.md` | `SAGE_RECALL_FLOOR`, Step 9 verification |

No code. No behaviour change.

## How to verify (junior dev)

```bash
git checkout docs/context-assembly-spec
```

Then, with #49–#53 deployed, run the Step 9 block from `RUNBOOK.md` verbatim. Every command in this PR is meant to be copy-pasteable — if one doesn't run as written, that's a bug in the docs.

Cross-check the endpoint table against reality:

```bash
grep -n '@app\.\(get\|post\|delete\)' src/sage_mcp_server.py
```

Every route there should appear in the spec table, and vice versa.

## Definition of done

- [ ] Endpoint table matches `@app.*` decorators in the server
- [ ] `/memory/context` request fields documented with types and defaults
- [ ] Absent-vs-budgeted-away distinction stated explicitly
- [ ] Recall line format documented field by field
- [ ] `SAGE_RECALL_FLOOR` documented as observational, with the sync warning
- [ ] Inspector access documented without a `?key=` pattern
- [ ] Step 9 block runs verbatim against a deployed host

## Merge order

**After #49–#53.** Merging early leaves documentation describing endpoints and log lines that don't exist yet.
