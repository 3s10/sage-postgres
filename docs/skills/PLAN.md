# Phased Plan: Procedural Memory for SAGE ("Skills")

Read `PRD.md` first. **Complete S0 and evaluate its kill criteria (PRD §7) before writing any
S1 code.** S0 is designed to end the project cheaply if the premise is wrong.

Each phase is independently shippable, independently revertible, and gated by acceptance
criteria.

## Phase overview

| Phase | Name | Touches | Risk | New schema | Spec |
|---|---|---|---|---|---|
| **S0** | Measure & decide | `docs/skills/baseline.md` only | None (read-only) | none | `s0_baseline.md` |
| S1 | Store + lifecycle | `schema/16_skills.sql`, endpoints | Low | `16_skills.sql` | `s1_store.md` |
| S2 | Extraction (drafts only) | `sage_consolidate.py` | Medium | none | `s2_extraction.md` |
| S3 | Review path | `scripts/skill_review.py` | Low | none | `s3_review.md` |
| S4 | Delivery (ships dark) | `memory_context`, client | Medium | none | `s4_delivery.md` |
| S5 | Verify vs S0 | `docs/skills/results.md` | Low | none | `s5_verification.md` |

## Dependency graph

```
S0 ──(kill criteria pass)──> S1 ──> S2 ──> S3 ──> S4 ──> S5
                │                          │
                └── criteria fail ──> STOP └── S3 gates S4: nothing can be
                    (record finding,        delivered before something can
                     close project)         be reviewed
```

- **S0 blocks everything.** No code until the premise is evidenced.
- **S1 before S2:** the worker needs somewhere to write drafts.
- **S3 before S4** is a hard ordering, not a preference. Building delivery first would create a
  window in which the only skills that exist are unreviewed ones — and the temptation to "just
  test it end to end" is exactly how PRD §2.1 gets violated.
- **S4 ships dark** (`SAGE_SKILL_TIER=off`), like Phase 4 of NapMem.
- **S5 compares against frozen S0 numbers only.**

## Ordering rationale

1. **Decide first (S0).** The R7-C4 exporter already produces the output that answers "is this
   worth building?" Run it, label the results, and be willing to stop.
2. **Storage before producers (S1).** Lifecycle and the `status <> 'active' OR reviewed_by IS NOT NULL`
   invariant land before anything can write drafts, so the safety property exists from the first
   row onward rather than being retrofitted.
3. **Extraction before review (S2).** Drafts must exist before there is anything to review.
4. **Review before delivery (S3).** See the dependency note above.
5. **Delivery last and dark (S4).** The riskiest phase for context regressions; enable per agent.
6. **Prove it (S5).**

## Phase detail

### S0 — Measure & decide (read-only)

**Deliverable:** `docs/skills/baseline.md`, and a go/no-go recorded against PRD §7.

1. Run the R7-C4 exporter dry-run over every profile:
   `python scripts/export_skills.py --all-profiles` (writes nothing).
2. For each proposed skill, record: track title, instruction count, and a 1–5 usefulness score.
3. Label rejections with a reason from a fixed taxonomy: *not a procedure*, *wrong ordering*,
   *incomplete*, *too generic*, *duplicate of an existing skill*.
4. Grep the episodic store for evidence of a procedure being re-derived across sessions
   (PRD §7.4). One concrete instance is enough; zero is a stop.
5. Build the **labelled trigger set**: 60 turns from real history, 30 that should activate a
   proposed skill and 30 that should not. This set is the only thing that makes R-3 and the
   §5 trigger metrics measurable, and it must be built now, before anyone has an opinion to
   defend.

**Exit:** PRD §7 criteria evaluated in writing. If any fails, record the finding in
`reviews/tencent_agent_memory_comparison.md` and close the project.

**Est.** 0.5–1 day.

### S1 — Store + lifecycle

- `schema/16_skills.sql`: table per PRD §8.1, RLS enabled + forced, grants added in the same
  migration (the R7-S1 lesson: a column-scoped grant that omits a filtered column is a silent
  outage — write the grant and a test for it together).
- Read endpoints: `GET /api/v1/skills` (list, status filter), `GET /api/v1/skills/{id}`.
- No write endpoint yet. Drafts arrive from the worker in S2; promotion is CLI in S3.

**Acceptance:**
- Fresh `deploy_schema.sh` creates the table with RLS forced.
- Inserting `status='active'` with `reviewed_by IS NULL` is **rejected by the database**.
- A second profile's key returns none of this profile's skills.
- `sage_app` can read/write skills but still cannot read `api_key_hash` (regression guard).

**Est.** 1–2 days.

### S2 — Extraction, drafts only

- New worker stage behind `SAGE_SKILL_EXTRACT=off|on`, running after reconciliation.
- LLM returns **record ids and an ordering**; step text is copied from records by code.
- Validator rejects: unknown id, non-`instruction` type, non-`active` status, wrong profile,
  or any step whose text differs from its cited record.
- Per-cycle cap; stops proposing when outstanding drafts for a profile reach the cap (R-8).

**Acceptance:**
- A test proves the worker **cannot** write `status='active'` — assert on the code path, not
  just the DB constraint, so both layers are independently verified.
- A test feeds the extractor a hostile LLM response (invented step text, foreign record id,
  superseded record) and asserts every case is rejected.
- Draft cap applies back-pressure and logs when it engages.
- Worker cycle time within +25% of the S0 measurement.

**Est.** 3–4 days.

### S3 — Review path

- `scripts/skill_review.py` with `list`, `show`, `promote`, `reject`, `retire`.
- `promote` sets `reviewed_by` (from `$USER` or `--reviewer`), `reviewed_at`, and
  `status='active'`; it refuses if a different active skill holds the same name.
- `show` renders the full skill with each step's cited record and that record's
  `source_message_ids`, so the reviewer can trace a step back to the conversation.
- Stale detection: flag skills whose cited records have since been superseded (R-5).

**Acceptance:**
- Promotion requires an explicit reviewer identity; there is no `--yes-to-all`.
- `show` displays provenance for every step.
- Rejecting a draft is recorded, not deleted, so the same skill is not re-proposed next cycle.
- Retiring an active skill takes effect on the next context request.

**Est.** 1–2 days.

### S4 — Delivery (ships dark)

- Add `skills` to `CONTEXT_LAYERS` between `topics` and `facts`.
- Only `status='active'`, only when `SAGE_SKILL_TIER != off`.
- Budgeted by existing `_fit_items` — whole skills only, drops counted in `budget.dropped`.
- Client: `SAGE_SKILL_TIER=off|passive` in `sage.env`, default `off`.

**Acceptance:**
- With `SAGE_SKILL_TIER=off`, the response is byte-identical to today's.
- No `draft` or `retired` skill ever appears in a response (test asserts directly).
- Trigger precision ≥ 0.80 and recall ≥ 0.60 on the S0 labelled set.
- hit@5 on the golden set within ±3% of the post-R7 baseline.
- `prefetch` p95 within ±10%.
- Skills-layer context cost ≤ 1,200 chars p95.

**Est.** 2–3 days.

### S5 — Verify vs S0

- Re-run the golden set and the labelled trigger set; write `docs/skills/results.md`.
- Report every §5 metric with its S0 baseline beside it.
- Explicitly confirm the binary invariant: zero unreviewed skills delivered.

**Est.** 1 day.

## Rollout strategy

- **Server first** for S1 and S4; old clients ignore the new layer entirely.
- **Worker:** run S2 with `--once` against one profile and read every draft by hand before
  scheduling it.
- **Client rollout:** one agent, watch 24h, then the rest — same as NapMem Phase 4.
- **Feature flags:**
  - `SAGE_SKILL_EXTRACT=off|on` (worker, S2)
  - `SAGE_SKILL_TIER=off|passive` (client, S4)
  - Both default `off`. The system is inert until someone opts in.

## Rollback per phase

| Phase | Rollback | Data loss? |
|---|---|---|
| S0 | n/a (read-only) | No |
| S1 | Table stays; nothing reads it | No |
| S2 | `SAGE_SKILL_EXTRACT=off` | No — drafts remain, inert |
| S3 | Stop using the CLI | No |
| S4 | `SAGE_SKILL_TIER=off` | No |

Every rollback is a flag flip. No phase requires a migration reversal, and no phase deletes
data — consistent with how `facts` and `topic_tracks` already behave.

## Estimated effort (junior dev)

| Phase | Est. |
|---|---|
| S0 | 0.5–1 day |
| S1 | 1–2 days |
| S2 | 3–4 days |
| S3 | 1–2 days |
| S4 | 2–3 days |
| S5 | 1 day |
| **Total** | **9–13 days**, of which S0 is the only one that must happen |

## Definition of done

- S0 baseline captured in `docs/skills/baseline.md` with a written go/no-go.
- All phase acceptance criteria pass.
- S5 report shows: acceptance rate ≥ 50%, trigger precision ≥ 0.80, no retrieval or latency
  regression, and **zero unreviewed skills delivered**.
- CI green, including the S2 hostile-extractor tests and the S4 "off means byte-identical" test.
- `docs/TECHNICAL_SPECIFICATION.md` documents the skills layer of `/memory/context`;
  `docs/OPERATIONS.md` documents the review workflow and both flags.
- `docs/napmem/RUNBOOK.md` gains a step for enabling extraction and delivery.

## What would make this project a failure

Worth stating plainly, because the failure modes here are quieter than usual:

1. **An unreviewed skill reaching a model.** Not a bug to fix and move on from — it means the
   invariant the whole design rests on did not hold, and the review gate needs rebuilding
   before anything else proceeds.
2. **A skill containing steps no record ever asserted.** Means R-2's validator failed and the
   LLM is authoring procedure text.
3. **Drafts accumulating unreviewed.** Means the review loop is too costly, and back-pressure
   (R-8) is masking rather than solving it.
4. **Shipping S1–S4 and never turning the flags on.** The most likely failure, and the reason
   S0 exists.
