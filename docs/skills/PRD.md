# PRD: Procedural Memory for SAGE ("Skills")

**Status:** Draft — **gated on Phase S0**; do not start S1 until S0's kill criteria are evaluated
**Author:** Claude (with Tristen), 2026-08-03
**Repo:** `3s10/sage-postgres` @ `ba2899f` (post-R7)
**Origin:** `reviews/tencent_agent_memory_comparison.md` §4.1 — the one capability gap the comparison found
**Predecessor:** R7-C4 (`scripts/export_skills.py`, PR #52) — an experiment whose verdict decides whether this project happens at all

---

## 1. The Five Ws

**WHO** is this for?

- Primary: the Hermes agents that use SAGE as long-term memory. Today they re-derive the same workflows every session.
- Secondary: Tristen as operator — fewer repeated corrections, and a place where "the way we do X here" is written down once.
- Implementers: any developer (junior-level OK) following the phase specs in this folder.

**WHAT** are we building?

A fifth memory type — **procedures** — alongside the existing four-layer pyramid. Concretely:

| Piece | What it is |
|---|---|
| `skills` table | Versioned procedures with a `draft → active → retired` lifecycle, provenance back to the records they were derived from |
| Worker extraction stage | Proposes **drafts only**, never activates anything |
| Review path | A human promotes `draft → active`. No automated path to `active` exists, by design |
| Delivery | Active skills reach the model as a budgeted layer of `/api/v1/memory/context`, reusing the R7-C1 mechanism |

**WHY** are we doing it?

SAGE's four record types — `fact`, `event`, `preference`, `instruction` — are all **declarative**. They record *what is true*. None captures *how to do a thing*, so procedural knowledge is either lost or scattered across individual `instruction` records that surface one at a time, in whatever order cosine similarity happens to return them.

The concrete failure: a workflow proven once ("deploy schema, then restart, never the other way round") is re-derived, re-explained, or re-discovered next session. The `instruction` records exist, but nothing assembles them into the ordered thing they collectively describe.

This is the only place where the Tencent comparison found SAGE lacking a *capability* rather than a convenience (§4.1). Everything else in that review was a refinement.

**WHY NOT** just keep `scripts/export_skills.py`?

Genuinely open — that is what Phase S0 decides. The script already projects `instruction` records grouped by topic track into Hermes skill files. If its output is good and a file-drop is enough, **this project should not happen** and the script plus a cron entry is the whole feature. S1 starts only if S0 shows the script's ceiling is real (see §7).

**WHY NOT** copy Tencent's skill store wholesale?

Theirs carries versions, resource files, trigger boundaries, execution steps, validation rules, per-asset ACLs, a review workflow and a team-sharing model (`skill-store.ts`, `skill-versioning.ts`, `skill-permission.ts`, `skill-resource-store.ts`, and more). Most of that serves multi-tenant SaaS requirements SAGE does not have — one operator, one fleet, no sharing boundary. We take **versioning** and **the review gate**, and leave ACLs, resource files and team sharing.

**WHEN?** S0 first (measure and decide), then S1–S5 (see `PLAN.md`). S0 blocks everything.

**WHERE** does the code live?

- Schema: `schema/16_skills.sql` onward, additive only.
- Worker: a new stage in `src/sage_consolidate.py`, behind a flag, running after record reconciliation.
- Server: new endpoints in `src/sage_mcp_server.py`; skills become a layer in `memory_context`.
- Review: CLI first (`scripts/skill_review.py`), extending the R7-C3 inspector only if the CLI proves insufficient.
- LLM calls: the same local Lemonade endpoint the consolidator already uses (`SAGE_LLM_URL`). Never a cloud API — memory content is personal data.

---

## 2. The central risk: a skill is not a fact

**This is the constraint that shapes every design decision below. Read it before anything else.**

A fact is reference material. If a fact is wrong, the agent says something wrong. A skill is *instruction-shaped*: it tells the agent what to do, in order. If a skill is wrong, the agent **does** something wrong.

SAGE already labels all stored memory `MEMORY_CONTEXT_CONTENT_TRUST = "stored_untrusted"`, and the R7-C3 inspector escapes every rendered value precisely because stored text is attacker-influencable. Skills take that same untrusted text and promote it into the position of instructions in a system prompt. That is a **prompt-injection amplifier**, and it is the reason this project is not simply "extract procedures with an LLM and inject them".

Three consequences, all non-negotiable:

1. **No automated path from extraction to activation.** The worker may only ever write `status = 'draft'`. Promotion to `active` requires a human action. There is no confidence threshold, no "auto-approve if score > X", no batch-approve-all. If the design ever grows one, this document is void.
2. **Skills are never assembled from raw conversation text.** A skill's steps must derive from already-extracted, already-reconciled `instruction` records, each of which carries `source_message_ids`. That keeps the PII guard and the reconciliation lifecycle in the path and gives every step a traceable origin.
3. **An active skill must be diffable and revocable.** Versioning exists so that "what changed and when" is answerable, and so a bad revision can be rolled back to a known-good one without losing history.

The second-order risk is subtler: a skill that is *correct but over-triggered* is also harmful, because it consumes context on turns where it is irrelevant. That is what makes trigger precision a first-class metric (§4) rather than a detail.

---

## 3. Goals

1. **Capture procedures that are currently re-derived.** A workflow explained once should be retrievable as an ordered whole, not as scattered assertions.
2. **Human-gated activation, always.** Nothing the model wrote reaches another model's instructions without a person saying yes. Measurable as a binary invariant: zero unreviewed skills ever delivered.
3. **Traceable steps.** Every step in an active skill links to the `instruction` record(s) it came from, which in turn link to source messages. "Why does it think that's the procedure?" is answerable.
4. **No latency regression.** Extraction runs in the existing background worker. The request path gains at most one additional layer in a query it already makes.
5. **Bounded context cost.** Skills are a budgeted layer under R7-C1, so they can never crowd out facts or history silently — anything withheld appears in `budget.dropped`.
6. **Reversible.** Versioned, with `retired` as a state rather than a delete, matching how `facts` uses `superseded_by`.

## 4. Non-Goals

- **No ACLs, no team sharing, no visibility model.** One operator, one fleet. RLS already provides per-profile isolation. If a second human ever shares this deployment, that is a separate project.
- **No resource files attached to skills.** Tencent supports bundling scripts and assets. Out of scope; a skill is text.
- **No RL, no trained navigation.** Same reasoning as NapMem: the fleet is small local models.
- **No new services.** The extraction stage runs inside the existing consolidation worker. No queue, no scheduler, no second daemon.
- **No new Python dependencies.**
- **No skill execution.** SAGE never runs a skill's steps. It stores and delivers text; the agent decides what to do.
- **No auto-generated triggers beyond a documented, dumb heuristic** until a benchmark justifies more (see §6, R-3).
- **No changes to tenancy, PII guard, rate limiting or the embedding model.**

## 5. Success Metrics

Baselines captured in Phase S0; final comparison in S5.

| Metric | How measured | Target |
|---|---|---|
| **Human acceptance rate of proposed drafts** | Of the first 40 drafts, fraction promoted to `active` without edits | ≥ 50% |
| **Draft rejection reasons** | Labelled taxonomy from S0/S2 review | No single reason > 40% (else fix that, not the pipeline) |
| **Trigger precision** | On a labelled set of 60 turns (30 relevant, 30 not), fraction of activations that were on relevant turns | ≥ 0.80 |
| **Trigger recall** | Of the 30 relevant turns, fraction where the skill activated | ≥ 0.60 |
| **Unreviewed skills delivered** | Count, from delivery logs | **0 — hard invariant** |
| **Context cost per activation** | `budget.used_chars` attributable to the skills layer | ≤ 1,200 chars p95 |
| **Retrieval regression** | hit@5 on the existing golden set, with skills layer enabled | Within ±3% of post-R7 baseline |
| **`prefetch` p95 latency** | Existing client harness | No regression (±10%) |
| **Steps with provenance** | Fraction of active-skill steps linking to a record id | 100% |
| **Worker cycle time** | Existing worker logs, before vs after the extraction stage | +≤ 25% |

Two of these deserve comment. **Trigger precision is weighted above recall** because a skill that fires on an irrelevant turn costs context and can mislead, whereas one that fails to fire leaves the agent exactly where it is today. And **"unreviewed skills delivered" is binary, not a rate** — any non-zero value is a P0, not a regression.

## 6. Risks & Mitigations

| ID | Risk | Mitigation |
|---|---|---|
| R-1 | **Poisoned skill.** Attacker-influenced memory content becomes agent instructions. | Human review gate is the only path to `active` (§2.1). Steps derive only from reconciled `instruction` records, which passed the PII/secret guard on write. Delivery labels the layer `stored_untrusted`, consistent with every other layer. |
| R-2 | **LLM invents steps that were never in memory.** | The extractor may only *select and order* existing `instruction` records; it may not author new step text. Every step carries a record id, and S2's validator rejects any step whose text does not match its cited record. This is the single most important check in the project. |
| R-3 | **Over-broad triggers burn context.** | Start with the documented dumb heuristic (track title + its ≥3-char words), measured against the labelled set. Any smarter scheme must beat it on the S0 set before shipping. Marked `ponytail:` in code with the upgrade condition. |
| R-4 | **Small models degrade when given more instruction-shaped context.** The NapMem ablation showed untrained small models with tools scored *worse* than passive retrieval (48.4 vs 54.1). | Skills ship dark. Delivery is gated per agent by a new `SAGE_SKILL_TIER=off\|passive` flag, defaulting `off`, and is opt-in exactly like `SAGE_TOOL_TIER`. Acceptance requires a no-regression check on the golden set for that agent's model class. |
| R-5 | **Skills drift out of date** as the underlying records are superseded. | A skill records the record ids and their versions at promotion time. When a cited record is superseded, the skill is flagged `stale` in the review surface. Stale skills keep working — silently deactivating a procedure the operator relies on would be worse — but they surface for re-review. |
| R-6 | **Extraction bloats worker cycles.** | The stage is flag-gated, runs after reconciliation, and is bounded by a per-cycle cap like `MAX_BATCHES_PER_CYCLE`. Metric in §5 caps growth at +25%. |
| R-7 | **The whole thing is unnecessary.** Existing `instruction` records plus retrieval may be good enough. | **S0 exists to kill the project.** Explicit criteria in §7. |
| R-8 | **Review becomes a chore and drafts pile up unreviewed.** | Cap outstanding drafts per profile (default 20); the worker stops proposing when the queue is full, and says so in its log line. A backlog should apply back-pressure, not grow. |

## 7. Kill criteria (evaluate at the end of S0)

**Do not start S1 unless all four hold.** Abandoning here is a good outcome, not a failed project — the finding is worth more than unused machinery.

1. Running `scripts/export_skills.py --profile <uuid>` over real data proposes **≥ 3 candidate skills** that a human would keep.
2. At least one proposed skill reads as a **coherent ordered procedure**, not a bag of assertions.
3. The gap between the script's output and something genuinely useful is **structural** (needs ordering, versioning, review, or selective delivery) rather than cosmetic. If a better prompt fixes it, fix the prompt and stop.
4. There is at least one concrete instance, findable in the episodic store, of a procedure being **re-derived across sessions** — evidence the problem is real for this deployment and not theoretical.

If (1) or (2) fails, the honest conclusion is *"SAGE's instruction records are too fragmented to project into skills without an LLM authoring pass"* — which R-2 forbids. Record it in the comparison review and close.

## 8. Design sketch (non-binding; S1 owns the details)

### 8.1 Storage

```sql
-- schema/16_skills.sql (additive; RLS identical to every other tenant table)
CREATE TABLE skills (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    profile_id    UUID NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,              -- slug, unique per profile per status='active'
    title         TEXT NOT NULL,
    summary       TEXT NOT NULL DEFAULT '',
    triggers      TEXT[] NOT NULL DEFAULT '{}',
    steps         JSONB NOT NULL DEFAULT '[]', -- [{text, record_id}] — record_id is mandatory (R-2)
    version       INT  NOT NULL DEFAULT 1,
    status        TEXT NOT NULL DEFAULT 'draft'
                  CHECK (status IN ('draft','active','retired')),
    supersedes    UUID NULL REFERENCES skills(id),
    source_track  UUID NULL REFERENCES topic_tracks(id),
    reviewed_by   TEXT NULL,                   -- who promoted it, and
    reviewed_at   TIMESTAMPTZ NULL,            -- when — both NULL while draft
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

Mirrors the `facts` lifecycle deliberately: `supersedes` rather than mutation, `retired` rather than delete. A `CHECK` enforcing `status <> 'active' OR reviewed_by IS NOT NULL` makes §2.1 a database invariant rather than a convention — the same instinct that puts tenant isolation in RLS instead of application code.

### 8.2 Extraction (worker)

Runs after `reconcile_record`, gated by `SAGE_SKILL_EXTRACT=on|off` (default `off`):

```
for each active topic track with ≥ MIN_INSTRUCTIONS active instruction records:
    if a draft or active skill already exists for this track and no cited record changed:
        skip
    ask the LLM to SELECT and ORDER record ids  (not to write text)
    validate: every returned id exists, is active, is an instruction, belongs to this profile
    validate: step text == cited record text     (R-2)
    write status='draft'
```

The LLM returns *ids and an ordering*. Step text is copied from the records by code, never from the model's output. That makes R-2 structurally impossible rather than prompt-dependent.

### 8.3 Review

CLI first — `scripts/skill_review.py list|show|promote|reject|retire`. Rationale: the review surface needs a write path, and the R7-C3 inspector is deliberately read-only with a `default-src 'none'` CSP. Adding mutation to it means adding CSRF protection, a session model and form handling to a page whose safety currently rests on having none of those. A CLI has none of that surface. Extend the inspector only if the CLI proves insufficient in practice.

### 8.4 Delivery

Skills become a fifth layer in `CONTEXT_LAYERS`, inserted between `topics` and `facts`:

```
profile (L3) → topics (L2) → skills → facts (L1) → messages (L0)
```

Above facts because a procedure is more distilled than the records it summarises; below topics because it is narrower. Budgeted by the existing `_fit_items`, so a skill that does not fit is dropped whole and counted in `budget.dropped` — never truncated, since half a procedure is worse than none (the same reasoning as R7-C1's whole-item rule, and more acute here).

Only `status='active'` skills are eligible, and only when the caller's `SAGE_SKILL_TIER` is not `off`.

---

## 9. Assumptions (correct these before S1 starts)

1. Hermes' plugin manifest (`client/hermes/plugin.yaml`) declares skills **statically** as a list of files, so a dropped file needs an agent restart to load. This PRD therefore delivers skills through `/memory/context` rather than the file-drop path — dynamic, no restart, and budget-governed. **Verify** the Hermes side accepts skill-shaped content in the prefetch block before S4.
2. The consolidation worker has spare cycle budget for one more LLM call per topic track per cycle.
3. One operator reviews drafts. If that becomes two, R-8's cap and the review CLI both need revisiting.
4. `instruction` records are the right substrate. If S0 shows procedures mostly live in `event` or `fact` records instead, S2's input set changes and the estimates move.
5. R7's `budget_chars` default (8000) leaves room for a skills layer. If S4 shows it does not, raising the default is a one-line change but needs its own no-regression check.

## 10. Open questions

1. **Does a skill belong to a topic track, or can it span tracks?** The sketch assumes one track per skill because that grouping already exists. A cross-track procedure ("release checklist" touching three tracks) may not fit. S1 decides; if it does not fit, `source_track` becomes a nullable array.
2. **What promotes a skill's version?** Editing steps clearly does. Does editing only triggers? Proposal: yes, since triggers change behaviour — but it makes versions churn.
3. **Should retired skills stay retrievable by explicit id?** Facts do (`superseded_by` chains are readable). Consistency says yes.
4. **Is `MIN_INSTRUCTIONS = 3` right?** Inherited from R7-C4 with no evidence. S0 produces the data to set it.

## 11. Document map

| File | Contents |
|---|---|
| `PRD.md` | This document — why, what, kill criteria |
| `PLAN.md` | Phase ordering S0–S5, rollout, rollback, effort |
| `../napmem/pr-r7-c4-skill-export.md` | The R7-C4 experiment this project either builds on or is killed by |
| `../../reviews/tencent_agent_memory_comparison.md` | §4.1 — where this gap was identified |
