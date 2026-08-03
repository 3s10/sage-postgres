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

The second-order risk is subtler: a skill that is *correct but over-triggered* is also harmful, because it consumes context on turns where it is irrelevant — and it does so on **every** turn, indefinitely. That is what makes trigger precision a first-class metric (§5) and cost control a first-class requirement (§9), rather than details.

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
| **Extraction cost** | `skill stage=extract` lines, tokens/day/profile (§9.2) | ≤ 25,000/day (hard cap, §9.1) |
| **Delivery cost** | `skill stage=deliver` lines, est_tok/day (§9.2) | ≤ 30,000/day |
| **Total cost** | extraction + delivery | ≤ 50,000/day — above this, §9.5 stop rule applies |
| **Promotion rate** | promoted ÷ proposed, rolling 30 days | ≥ 20% — below this is a stop, not a tuning problem |
| **Skills never activating** | activations = 0 over 14 days | 0 such skills (retire them) |
| **Skills over-firing** | activation on > 50% of turns | 0 such skills |
| **Budget self-disables** | `budget hits` in `report_skills.py` | 0 |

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

**Do not start S1 unless all six hold.** Abandoning here is a good outcome, not a failed
project — the finding is worth more than unused machinery.

### 7.0 Pre-registration (do this before generating any output)

Kill criteria that are scored after seeing the results are decoration; it is too easy to
rationalise a borderline skill into the "keep" column. So, **in this order**:

1. Write the scoring rubric into `docs/skills/baseline.md` and commit it.
2. Only then run the exporter.
3. Score without re-reading the rubric's thresholds.

The rubric is a fixed 1–5 scale, and a "keep" is **≥ 4**:

| Score | Meaning |
|---|---|
| 5 | I would follow these steps as written, in this order, with no edits |
| 4 | Useful; needs at most a wording tweak |
| 3 | Right subject, wrong content or order — would need rewriting |
| 2 | A list of related assertions, not a procedure |
| 1 | Incoherent or wrong |

**Score blind to source.** Interleave the LLM-proposed orderings with the negative controls
from §7.5 and shuffle before scoring, so the scorer does not know which is which.

### 7.1 Volume

≥ **3** proposed skills score ≥ 4, out of **at most 12** proposed. If the exporter proposes 40
and 3 are good, that is a 7.5% hit rate and a review burden that fails R-8 — **that is a stop**,
not a pass. Record both numerator and denominator.

### 7.2 Coherence

≥ **1** proposed skill scores **5** — followable as written, no edits. If the ceiling across
every proposal is 4, the output is "useful notes", which `instruction` retrieval already
provides.

### 7.3 The gap is structural

For each skill scoring 3, record which single change would move it to ≥ 4, choosing from:
`ordering` · `selection` · `wording` · `missing-step` · `nothing-would`.

**Pass requires that `wording` is not the modal answer.** If most near-misses are wording
problems, the fix is a better extraction prompt in `export_skills.py`, not a subsystem —
make that change and stop.

### 7.4 The problem is real here

≥ **3 distinct occasions in the last 30 days** where a procedure was re-derived across
sessions, each cited by `message_id` in `baseline.md`. One anecdote is not evidence, and
"I'm sure it happens" is not either. If you cannot find three by searching the episodic store,
the problem is not yet costly enough to justify 9–13 days.

### 7.5 Negative control — extraction must beat doing nothing

This is the criterion most likely to kill the project, and the one that makes the rest
falsifiable.

For every proposed skill, also generate two controls over the *same* record set:

- **C1 — shuffled:** the same records in random order.
- **C2 — recency:** the same records ordered by `created_at`, no LLM involved.

Score all three blind. **Pass requires the LLM ordering to beat both controls by ≥ 1.0 mean
points** across the proposal set.

If C2 ties the LLM ordering, then ordering by recency is the whole feature and it costs zero
tokens — ship a 20-line change to `export_skills.py` and close this project. If C1 ties it,
order does not matter for this content, which means these are not procedures.

### 7.6 The cost is bearable

Estimate the steady-state token cost from the S0 run (§9.2 gives the method). **Pass requires
projected extraction cost ≤ 25,000 tokens/day** at current conversation volume. Above that,
either reduce cadence or stop — memory that costs more than it saves is not a feature.

### If it fails

Record the outcome in `reviews/tencent_agent_memory_comparison.md` and close. The likely
finding — *"SAGE's instruction records are too fragmented to project into skills without an LLM
authoring pass"* — is one R-2 forbids, so it closes the project rather than motivating a
workaround.

**S0 is also time-boxed: if it exceeds 2 days, stop and treat that as a failure signal.** A
premise that takes longer than that to evidence is not a premise you should spend 9–13 days on.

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

## 9. Knowing whether it works — and not paying for it when it doesn't

Everything in this project spends tokens twice: once in the worker to extract, and again on
**every agent turn** to deliver. Delivery is the expensive one, because it recurs. A skills
layer that is present but useless is the worst outcome in this document — it costs on every
turn, forever, and looks fine.

So the system must (a) report what it costs, (b) report signals that distinguish working from
merely running, and (c) **stop spending on its own** when it exceeds a budget. All three are
requirements, not nice-to-haves, and they land in the same phase as the thing they measure.

### 9.1 Fail-closed token budget

`SAGE_SKILL_TOKEN_BUDGET_DAILY` (default **25,000**) caps extraction tokens per profile per UTC
day. The counter lives on `consolidation_state` (two added columns: the day, and the running
total), so it is transactional with the work it accounts for and survives restarts.

On exceed, the extraction stage **disables itself for the rest of the day** and logs at
WARNING. It does not skip one track and carry on; it stops. The default is deliberately low —
low enough that a runaway is capped before it matters, and raising it is a conscious act.

`SAGE_SKILL_TIER=off` remains the master switch for delivery and is independent of this budget.
There is no configuration in which extraction runs unmetered.

### 9.2 Token accounting

Both stages emit one flat `key=value` line, in the same shape as R7-C2's recall telemetry, for
the same reasons — it survives journald, `docker logs` and plain files identically, and parses
with one regex:

```
skill stage=extract profile=<id> tracks=4 proposed=1 rejected=3 prompt_tok=2210 completion_tok=180 day_total=6430 budget=25000
skill stage=deliver  skill_id=<id> name=grc-pipeline chars=740 est_tok=185 layer_dropped=0
```

`est_tok` is `chars/4` — an estimate, and labelled as one. The server has no tokenizer and must
not load one (the same call R7-C1 made for `budget_chars`). It is consistently wrong in the same
direction, which is all a trend needs.

`scripts/report_skills.py` aggregates the stream, mirroring `report_recall.py`:

```
$ journalctl -u sage --since '7 days ago' | python scripts/report_skills.py

EXTRACTION          tokens/day   proposed   rejected   budget hits
  last 7 days            4,120        1.4        3.1             0

DELIVERY          activations   est_tok/day   % of turns
  grc-pipeline            118         21,830        61%   <-- over-firing (§9.4)
  release-check            12          2,140         6%
  openscan-trays            0              0         0%   <-- never fires (§9.4)

TOTAL est_tok/day: 28,090
```

### 9.3 What "working" means, stated honestly

**Per-turn usefulness is not measurable.** There is no signal that says "this skill helped on
this turn" without a human labelling every turn, and building a proxy for it would be inventing
a metric to feel measured. This document will not pretend otherwise.

What *is* measurable, and what we use instead:

| Question | Signal | Where |
|---|---|---|
| Is extraction producing anything worth keeping? | promotion rate: promoted ÷ proposed | `report_skills.py` |
| Are the triggers any good? | precision/recall on the S0 labelled set | S4 acceptance, re-run in S5 |
| Does it hurt existing retrieval? | hit@5 on the golden set, skills on vs off | S5 |
| Is any individual skill earning its cost? | activations and est_tok/day per skill | `report_skills.py` |
| What is it costing in total? | est_tok/day, extraction + delivery | `report_skills.py` |

The honest summary: we can prove it is **not** working, and we can prove it is **not harming**
retrieval, and we can price it exactly. We cannot prove per-turn benefit, and any claim to have
done so should be distrusted.

### 9.4 Failure signatures — read this table when something feels off

Each row is a pattern in `report_skills.py` output, what it means, and what to do. These are the
"something failed" alarms, in one place.

| Signature | Means | Do |
|---|---|---|
| `proposed=0` for 7 consecutive days | Extraction finds nothing; no track reaches `MIN_INSTRUCTIONS` | Check instruction volume. If genuinely zero, **turn extraction off** — it is spending tokens for nothing |
| `budget hits > 0` | Daily cap reached; stage self-disabled | Investigate *before* raising the cap. A jump usually means track churn, not more knowledge |
| Draft queue at cap (R-8) for > 7 days | Review is not happening | Either review, or set `SAGE_SKILL_EXTRACT=off`. Proposing drafts nobody reads is pure waste |
| Promotion rate < 20% over 20+ proposals | Extraction quality is poor | Stop. This is the S0 kill criteria failing late — revisit §7.1 with real data |
| A skill with **0 activations in 14 days** | Trigger too narrow, or the skill is irrelevant | Retire it. It costs review attention and clutters the report |
| A skill activating on **> 50% of turns** | Trigger too broad (R-3) | Narrow the triggers or retire. This is the top token-waster |
| Delivery `est_tok/day` > extraction `est_tok/day` × 10 | Delivery dominates cost | Expected — but check it against value. Two or three skills firing constantly can outspend the entire worker |
| `layer_dropped > 0` regularly | Skills are being budgeted out (R7-C1) | The layer is not fitting. Raise `budget_chars` deliberately or retire skills — do not ignore it |
| hit@5 down > 3% with skills on | Skills are crowding out facts | `SAGE_SKILL_TIER=off` immediately; this is a regression, not a trade-off |
| Total `est_tok/day` > 50,000 | Cost has outgrown the benefit case | Retire the lowest-activation skills first, then reconsider the project |

### 9.5 The stop rule

**If, 30 days after S4 ships, the promotion rate is below 20% or total `est_tok/day` exceeds
50,000 with no skill scoring above 4 on re-review: set both flags to `off` and retire the
subsystem.** Leave the schema in place — it holds data and costs nothing idle.

Writing this rule down now, before anyone is invested, is the point. A subsystem that quietly
costs tokens forever because nobody scheduled the decision to remove it is the specific failure
this section exists to prevent.

## 10. Assumptions (correct these before S1 starts)

1. Hermes' plugin manifest (`client/hermes/plugin.yaml`) declares skills **statically** as a list of files, so a dropped file needs an agent restart to load. This PRD therefore delivers skills through `/memory/context` rather than the file-drop path — dynamic, no restart, and budget-governed. **Verify** the Hermes side accepts skill-shaped content in the prefetch block before S4.
2. The consolidation worker has spare cycle budget for one more LLM call per topic track per cycle.
3. One operator reviews drafts. If that becomes two, R-8's cap and the review CLI both need revisiting.
4. `instruction` records are the right substrate. If S0 shows procedures mostly live in `event` or `fact` records instead, S2's input set changes and the estimates move.
5. R7's `budget_chars` default (8000) leaves room for a skills layer. If S4 shows it does not, raising the default is a one-line change but needs its own no-regression check.

## 11. Open questions

1. **Does a skill belong to a topic track, or can it span tracks?** The sketch assumes one track per skill because that grouping already exists. A cross-track procedure ("release checklist" touching three tracks) may not fit. S1 decides; if it does not fit, `source_track` becomes a nullable array.
2. **What promotes a skill's version?** Editing steps clearly does. Does editing only triggers? Proposal: yes, since triggers change behaviour — but it makes versions churn.
3. **Should retired skills stay retrievable by explicit id?** Facts do (`superseded_by` chains are readable). Consistency says yes.
4. **Is `MIN_INSTRUCTIONS = 3` right?** Inherited from R7-C4 with no evidence. S0 produces the data to set it.

## 12. Document map

| File | Contents |
|---|---|
| `PRD.md` | This document — why, what, kill criteria |
| `PLAN.md` | Phase ordering S0–S5, rollout, rollback, effort |
| `../napmem/pr-r7-c4-skill-export.md` | The R7-C4 experiment this project either builds on or is killed by |
| `../../reviews/tencent_agent_memory_comparison.md` | §4.1 — where this gap was identified |
