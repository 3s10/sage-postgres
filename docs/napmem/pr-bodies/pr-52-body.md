## Summary

**R7-C4 — this is an experiment, not a feature.** Projects existing `instruction` records into Hermes skill files so we can judge whether procedural memory is worth building properly.

**Do not merge on schedule pressure.** There are explicit decision criteria at the bottom; if the output fails them, close this PR — the finding is worth more than the code.

## Problem (with example)

SAGE's four record types (`fact`, `event`, `preference`, `instruction`) are all **declarative** — they describe *what is true*, never *how to do a thing*. That's the one genuine capability gap the [`TencentDB-Agent-Memory`](https://github.com/TencentCloud/TencentDB-Agent-Memory) comparison found: their Skill store extracts reusable procedures with versions, triggers and ACLs, and SAGE has no analogue at all.

But the raw material is already here:

- `instruction` records are **procedural by definition** — "always run schema verify before deploying", "never use psql against SAGE"
- `topic_tracks.record_ids` already **groups related records**
- Hermes already **loads markdown skills** with YAML frontmatter (`client/hermes/SKILL.md`)

A topic track whose supporting records include several instructions is structurally a skill nobody wrote down. Only the projection is missing.

## Why a script, not a feature

The open question isn't "can we generate skill files" — it's **"are the generated files any good?"** That's answerable in ten minutes with a dry run and unanswerable by argument.

No new table, no new endpoint, no new dependency, no hot-path cost, no worker change. If the output is useful the upgrade path is obvious; if not, `git rm` is the entire rollback.

## What it deliberately does not do

- **No LLM rewriting.** Record text is verbatim. An LLM pass would produce prettier skills and invent steps that were never in the memory — the exact thing that makes generated skills untrustworthy.
- **No trigger inference.** Triggers are the track title plus its ≥3-char words. Anything smarter is unvalidatable without a retrieval benchmark, and an unvalidated trigger list is *worse* than a narrow one — it fires on unrelated turns and burns context. Marked `ponytail:` in source with the upgrade condition.
- **No versioning/ACLs/review.** Tencent has all three. None earns its keep before the output proves useful.
- **No writes by default.** Dry run prints the plan; `--write` is explicit.

## The part worth reviewing carefully

Topic titles and record text are **model-authored and unconstrained**. A title with a colon or quote yields a skill file Hermes *silently* fails to parse — and a silently unloaded skill is worse than no skill, because nothing reports it.

- `_yaml_quote()` collapses newlines, escapes backslashes **then** quotes (reverse order double-escapes), wraps in double quotes. `test_parses_as_yaml_frontmatter` round-trips a hostile title through `yaml.safe_load`.
- `_slug()` constrains filenames to `^[a-z0-9-]+$` with a `"skill"` fallback — `a/b`, `C:\path` and `..` are all legal titles and none may become a path.
- `collect()` sets `app.current_profile_id` explicitly, so RLS applies. **Worth a look** — a script connecting directly to the DB is exactly where a tenant leak would hide.

## Files changed

| File | Change |
|---|---|
| `scripts/export_skills.py` | **New** — dry-run-by-default exporter |
| `tests/test_export_skills.py` | **New** — 23 pure tests, no DB |
| `docs/napmem/pr-r7-c4-skill-export.md` | **New** — plan, non-goals, decision criteria |

No server, worker or schema change.

## Verification status

**Verified against a live PostgreSQL** (pgvector/pgvector:pg16, schema via `deploy_schema.sh`):

```
full suite, no DB:    141 passed, 25 skipped
full suite, live DB:  166 passed, 0 failed, 0 skipped
main baseline:        143 passed
```

No integration tests here by design — the script's value can only be judged by running the dry run against *your* data, which is the decision criteria below.

Independent of [#57](https://github.com/3s10/sage-postgres/pull/57) — verified passing both with and without that fix applied.

## How to verify (junior dev)

```powershell
git checkout feat/skill-emit-experiment
$env:PYTHONPATH = "src"
python -m pytest tests/test_export_skills.py -v   # 23 passed, no DB
python -m pytest tests -q                         # 141 passed, 25 skipped
```

Then run the actual experiment — nothing is written:

```bash
export SAGE_DSN="postgresql://sage_app:...@localhost/sage"
python scripts/export_skills.py --profile <uuid>
#   plan  ~/.hermes/skills/grc-pipeline.md (4 instructions)
#   skip  'OpenScan trays': 2 instruction record(s), need 3
```

The plan doc has a snippet to print the full generated content before writing anything.

## Decision criteria — read before approving

Merge **only** if the generated files are ones a human would keep:

- [ ] At least one skill reads as a coherent procedure, not a bag of assertions
- [ ] Triggers don't obviously over-fire
- [ ] The threshold yields a sensible file count (not 0, not 40)

If it fails these, **close this PR**. "SAGE's instruction records are too fragmented to project into skills without an LLM pass" is a genuinely useful finding and beats merging machinery nobody uses.

## Definition of done

- [ ] Dry run default; `--write` required to touch the filesystem
- [ ] Skipped tracks reported with counts, never silently dropped
- [ ] Hostile titles produce parseable YAML and safe filenames
- [ ] Frontmatter round-trips through `yaml.safe_load`
- [ ] Instruction text verbatim — no paraphrasing
- [ ] Generated files carry a provenance warning
- [ ] Another profile's tracks never appear

## Merge order

Fully independent — touches no file that any other R7 PR touches.

## Related docs

- [`docs/napmem/pr-r7-c4-skill-export.md`](docs/napmem/pr-r7-c4-skill-export.md)
- [`reviews/tencent_agent_memory_comparison.md`](reviews/tencent_agent_memory_comparison.md) (PR #54)
