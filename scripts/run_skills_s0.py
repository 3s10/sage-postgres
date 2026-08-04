#!/usr/bin/env python3
"""Phase S0 helper: measure export_skills.py output for kill-criteria evaluation.

Read-only against Postgres. Does not write skill files unless --write is passed
through to export_skills (not recommended during S0 measurement).

Usage:
    SAGE_DSN=postgresql://sage_app@... \\
        python scripts/run_skills_s0.py --profile <uuid> --json s0-report.json

    python scripts/run_skills_s0.py --all-profiles --json s0-all.json

Outputs:
    - proposal count (denominator for PRD §7.1)
    - per-candidate: title, instruction count, C1 shuffled ids, C2 recency order
    - JSON suitable for blind scoring worksheet in docs/skills/baseline.md
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from export_skills import MIN_INSTRUCTIONS, collect  # noqa: E402

import asyncpg  # noqa: E402


def _variants(instructions: list[str]) -> dict:
    """PRD §7.5 negative controls over the same instruction texts."""
    c1 = instructions.copy()
    random.shuffle(c1)
    # ponytail: export already orders DESC by created_at; C2 reverses to ASC recency
    c2 = list(reversed(instructions))
    return {
        "proposal": instructions,
        "c1_shuffled": c1,
        "c2_recency": c2,
    }


async def _profile_ids(dsn: str) -> list[str]:
    conn = await asyncpg.connect(dsn)
    try:
        rows = await conn.fetch("SELECT id FROM profiles ORDER BY created_at")
        return [str(r["id"]) for r in rows]
    finally:
        await conn.close()


async def measure(dsn: str, profile_id: str) -> dict:
    conn = await asyncpg.connect(dsn)
    try:
        candidates = await collect(conn, profile_id)
    finally:
        await conn.close()

    proposed = []
    skipped = []
    for c in candidates:
        n = len(c["instructions"])
        row = {
            "title": c["title"],
            "summary": c["summary"],
            "instruction_count": n,
        }
        if n < MIN_INSTRUCTIONS:
            skipped.append(row)
        else:
            row["variants"] = _variants(c["instructions"])
            proposed.append(row)

    return {
        "profile_id": profile_id,
        "min_instructions": MIN_INSTRUCTIONS,
        "proposed_count": len(proposed),
        "skipped_count": len(skipped),
        "proposed": proposed,
        "skipped": skipped,
        "thresholds": {
            "volume_pass": "3+ proposed score >=4 out of <=12 proposed",
            "coherence_pass": "at least one score of 5",
            "negative_control_pass": "mean(P) >= mean(C1)+1.0 and mean(P) >= mean(C2)+1.0",
            "max_proposed_denominator": 12,
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="S0 measurement for skills kill criteria")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--profile", help="profile UUID")
    group.add_argument("--all-profiles", action="store_true", help="measure every profile")
    ap.add_argument("--dsn", default=os.getenv("SAGE_DSN"), help="defaults to SAGE_DSN")
    ap.add_argument("--json", dest="json_path", type=Path, help="write full report JSON")
    ap.add_argument("--seed", type=int, default=42, help="RNG seed for C1 shuffle (reproducible)")
    args = ap.parse_args()

    if not args.dsn:
        print("SAGE_DSN or --dsn required", file=sys.stderr)
        return 1

    random.seed(args.seed)
    profile_ids = (
        asyncio.run(_profile_ids(args.dsn))
        if args.all_profiles
        else [args.profile]  # type: ignore[list-item]
    )
    if not profile_ids:
        print("no profiles found", file=sys.stderr)
        return 1

    reports = [asyncio.run(measure(args.dsn, pid)) for pid in profile_ids]
    report = reports[0] if len(reports) == 1 else {"profiles": reports}

    if len(reports) == 1:
        pid = profile_ids[0]
        print(f"S0 report profile={pid}")
        print(f"  proposed={report['proposed_count']}  skipped={report['skipped_count']}  "
              f"(min_instructions={MIN_INSTRUCTIONS})")
        for p in report["proposed"]:
            print(f"  + {p['title']!r} ({p['instruction_count']} instructions)")
        for s in report["skipped"]:
            print(f"  - skip {s['title']!r} ({s['instruction_count']} instructions)")

        if report["proposed_count"] > 12:
            print("\nWARN: proposed_count > 12 — PRD §7.1 likely FAIL even if 3 score >=4", file=sys.stderr)
    else:
        total_proposed = sum(r["proposed_count"] for r in reports)
        print(f"S0 report profiles={len(reports)}  total_proposed={total_proposed}")
        for r in reports:
            print(f"  {r['profile_id']}: proposed={r['proposed_count']} skipped={r['skipped_count']}")
            if r["proposed_count"] > 12:
                print(f"    WARN: proposed_count > 12 for {r['profile_id']}", file=sys.stderr)

    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nWrote {args.json_path}")

    print("\nNext: score blind using docs/skills/baseline.md rubric (committed before this run).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
