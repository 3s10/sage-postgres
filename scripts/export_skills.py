#!/usr/bin/env python3
"""Export accumulated `instruction` records as Hermes skill files (R7-C4).

**This is an experiment.** It is deliberately a standalone script rather than a
worker stage or an API endpoint, because the open question is not "can we
generate skill files" — it is "are the generated files any good?" Run it, read
the output, and only then decide whether procedural memory deserves real
machinery. See docs/napmem/pr-r7-c4-skill-export.md for the reasoning.

## What it does

SAGE already stores four record types, and one of them — `instruction` — is
procedural by definition ("always run the schema verify before deploying",
"never use psql against SAGE, use the CLI"). Those records are currently only
reachable through retrieval, one at a time, in whatever order similarity
happens to return them.

Topic tracks already group related records: `topic_tracks.record_ids` holds the
supporting fact ids for each track. So a track whose supporting records include
several instructions is, structurally, a skill that nobody has written down.
This script materializes exactly that:

    topic track + its instruction records  ->  one <slug>.md Hermes skill

No LLM call, no new table, no new dependency. It is a projection of data that
already exists into a file format Hermes already loads.

## What it deliberately does not do

- **No LLM rewriting.** Record text is emitted verbatim. An LLM pass would make
  prettier skills and would also invent steps that were never in the memory,
  which is the failure mode that makes generated skills untrustworthy.
- **No trigger inference.** Triggers come from the track title, nothing more.
  Cleverness here is unverifiable without a benchmark.
- **No versioning, no ACLs, no review workflow.** Tencent's skill store has all
  three; none is worth building before the output has proved useful.
- **No writes by default.** Dry-run prints a plan; `--write` is explicit.

## Usage

    # See what would be produced, without touching the filesystem
    SAGE_DSN=postgresql://sage_app:...@localhost/sage \\
        python scripts/export_skills.py --profile <uuid>

    # Write them
    python scripts/export_skills.py --profile <uuid> --write --out ~/.hermes/skills

    # Every profile (single-tenant hosts)
    python scripts/export_skills.py --all-profiles --write

Exit codes:
    0  ran successfully (including "nothing met the threshold")
    1  no profile selected, or the profile does not exist
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path

import asyncpg

# A track needs at least this many instruction records before it is worth a
# skill file. Two instructions are a note; three start to look like a procedure.
# Tune from real output — that is the whole point of the experiment.
MIN_INSTRUCTIONS = 3
# Hermes reads the description in listings before deciding to load a skill, so
# it must stay short enough to scan.
MAX_DESCRIPTION = 300


def _slug(title: str) -> str:
    """Filesystem-safe, collision-resistant stem for a skill file.

    Lowercases, replaces every run of non-alphanumerics with a single hyphen,
    and trims. Empty or fully-symbolic titles fall back to "skill" so the
    caller never has to handle an empty filename.

    Args:
        title: topic track title, which is model-authored and unconstrained.

    Returns:
        A slug matching ^[a-z0-9-]+$.
    """
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug or "skill"


def _triggers(title: str) -> list[str]:
    """Derive trigger phrases from the track title.

    Intentionally dumb: the full title, plus each word of three or more
    characters. Anything smarter (synonym expansion, LLM-generated triggers)
    cannot be validated without a retrieval benchmark, and an unvalidated
    trigger list is worse than a narrow one — it fires the skill on unrelated
    turns and burns context.

    ponytail: title-derived only; revisit if and only if a benchmark shows
    missed activations.

    Args:
        title: topic track title.

    Returns:
        Deduplicated trigger phrases, order-stable.
    """
    words = [w for w in re.split(r"[^a-z0-9]+", title.lower()) if len(w) >= 3]
    out: list[str] = []
    for candidate in [title.lower().strip(), *words]:
        if candidate and candidate not in out:
            out.append(candidate)
    return out


def _yaml_quote(value: str) -> str:
    """Quote a string for a YAML frontmatter scalar.

    Track titles and record text are model-authored, so they may contain
    colons, quotes and newlines — all of which break an unquoted YAML scalar
    and would produce a skill file Hermes silently fails to parse. Double-quote
    style with backslash escaping handles every case.

    Args:
        value: raw text.

    Returns:
        A double-quoted YAML scalar, newlines collapsed to spaces.
    """
    collapsed = " ".join(value.split())
    escaped = collapsed.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def render_skill(title: str, summary: str, instructions: list[str]) -> str:
    """Render one Hermes skill file.

    Matches the frontmatter shape of `client/hermes/SKILL.md` (name,
    description, triggers) so Hermes loads these with no loader changes.

    The body carries a provenance note on purpose. These files are generated
    from memory records and will be regenerated; an operator who edits one by
    hand needs to know it is not a source file.

    Args:
        title: topic track title, used for the name and triggers.
        summary: track summary, used for the description.
        instructions: verbatim instruction record texts, newest first.

    Returns:
        Complete markdown file content.
    """
    description = " ".join((summary or title).split())[:MAX_DESCRIPTION]
    trigger_lines = "\n".join(f"  - {_yaml_quote(t)}" for t in _triggers(title))
    steps = "\n".join(f"- {' '.join(i.split())}" for i in instructions)
    return (
        "---\n"
        f"name: {_slug(title)}\n"
        f"description: {_yaml_quote(description)}\n"
        "triggers:\n"
        f"{trigger_lines}\n"
        "---\n"
        "\n"
        f"# {title}\n"
        "\n"
        "> Generated by `scripts/export_skills.py` from SAGE `instruction` records.\n"
        "> Edits here are overwritten on the next export — change the underlying\n"
        "> memory records instead, or drop this file and write a real skill.\n"
        "\n"
        "## Instructions\n"
        "\n"
        f"{steps}\n"
    )


async def collect(conn: asyncpg.Connection, profile_id: str) -> list[dict]:
    """Gather export candidates for one profile.

    Reads active topic tracks and, for each, the active `instruction` records
    among its supporting `record_ids`. Tracks below MIN_INSTRUCTIONS are
    returned too, with their count, so the caller can report what was skipped
    rather than silently dropping it.

    RLS note: this connects with whatever role SAGE_DSN names. Unlike the API,
    it sets `app.current_profile_id` explicitly, so the same tenant boundary
    that protects the HTTP layer applies here.

    Args:
        conn: open asyncpg connection.
        profile_id: tenant whose tracks to read.

    Returns:
        One dict per active track: title, summary, instructions (list[str]).
    """
    await conn.execute("SELECT set_config('app.current_profile_id', $1, true)", profile_id)
    tracks = await conn.fetch(
        "SELECT title, summary, record_ids FROM topic_tracks "
        "WHERE profile_id = $1 AND status = 'active' ORDER BY updated_at DESC",
        profile_id,
    )
    out = []
    for track in tracks:
        ids = list(track["record_ids"] or [])
        instructions = []
        if ids:
            rows = await conn.fetch(
                "SELECT text FROM facts WHERE profile_id = $1 AND id = ANY($2::uuid[]) "
                "AND fact_type = 'instruction' AND status = 'active' "
                "ORDER BY created_at DESC",
                profile_id, ids,
            )
            instructions = [r["text"] for r in rows]
        out.append({
            "title": track["title"],
            "summary": track["summary"],
            "instructions": instructions,
        })
    return out


async def fetch_profile_ids(dsn: str) -> list[str]:
    """All profile UUIDs via list_profile_ids() — sage_app cannot SELECT created_at."""
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch("SELECT list_profile_ids()")
        return [str(r["list_profile_ids"]) for r in rows]
    finally:
        await conn.close()


async def run(dsn: str, profiles: list[str], out_dir: Path, write: bool) -> int:
    """Export skills for each profile; returns the number of files planned/written."""
    conn = await asyncpg.connect(dsn)
    try:
        written = 0
        for profile_id in profiles:
            for candidate in await collect(conn, profile_id):
                count = len(candidate["instructions"])
                title = candidate["title"]
                if count < MIN_INSTRUCTIONS:
                    print(
                        f"  skip  {title!r}: {count} instruction record(s), "
                        f"need {MIN_INSTRUCTIONS}"
                    )
                    continue
                path = out_dir / f"{_slug(title)}.md"
                content = render_skill(title, candidate["summary"], candidate["instructions"])
                if write:
                    out_dir.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                    print(f"  write {path} ({count} instructions)")
                else:
                    print(f"  plan  {path} ({count} instructions)")
                written += 1
        return written
    finally:
        await conn.close()


def main() -> int:
    """CLI entry point. See module docstring for usage and exit codes."""
    ap = argparse.ArgumentParser(description="Export SAGE instruction records as Hermes skills")
    ap.add_argument("--dsn", default=os.getenv("SAGE_DSN"), help="defaults to $SAGE_DSN")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--profile", help="profile UUID to export")
    group.add_argument("--all-profiles", action="store_true", help="every profile in the database")
    ap.add_argument("--out", type=Path, default=Path.home() / ".hermes" / "skills",
                    help="output directory (default: ~/.hermes/skills)")
    ap.add_argument("--write", action="store_true",
                    help="actually write files; without this, prints the plan only")
    args = ap.parse_args()

    if not args.dsn:
        print("no DSN: pass --dsn or set SAGE_DSN", file=sys.stderr)
        return 1

    profiles = [args.profile] if args.profile else asyncio.run(fetch_profile_ids(args.dsn))
    if not profiles:
        print("no profiles found", file=sys.stderr)
        return 1

    mode = "WRITE" if args.write else "DRY RUN (pass --write to create files)"
    print(f"skill export — {mode} — {len(profiles)} profile(s) -> {args.out}")
    n = asyncio.run(run(args.dsn, profiles, args.out, args.write))
    print(f"{n} skill file(s) {'written' if args.write else 'planned'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
