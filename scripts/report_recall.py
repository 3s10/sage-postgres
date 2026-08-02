#!/usr/bin/env python3
"""Aggregate SAGE recall telemetry lines into a drift report (R7-C2).

The server emits one flat `key=value` line per retrieval (see `_log_recall` in
``src/sage_mcp_server.py``)::

    2026-08-02 11:04:17 INFO [a1b2c3] recall endpoint=context hybrid=1 \
returned=5 usable=4 top=0.7912 median=0.5140 empty=0

This script turns a stream of those lines into the numbers you actually watch:
how often retrieval came back empty, and where the score distribution sits.
A slow rise in ``empty_rate`` or a slow fall in ``p50_top`` is the signature of
a degrading index, a client that started sending unnormalized embeddings, or a
corpus that outgrew ``top_k``.

Why parse logs instead of querying a table: recall telemetry is high-volume and
low-value-per-row, so it does not earn an INSERT on the retrieval hot path. The
ceiling is your log retention — if you need history beyond what journald keeps,
promote the emitter to a table and add a policy in ``schema/08_retention.sql``.

Usage:
    # Last day, straight from journald
    journalctl -u sage --since "24 hours ago" | python scripts/report_recall.py

    # From files (plain or rotated)
    python scripts/report_recall.py /var/log/sage/*.log

    # Machine-readable, e.g. for a cron that alerts on empty_rate
    journalctl -u sage --since "1 hour ago" \
        | python scripts/report_recall.py --json

    # Compare against a previous run to see drift
    python scripts/report_recall.py --json yesterday.log > a.json
    python scripts/report_recall.py --json today.log     > b.json

Exit codes:
    0  report produced
    1  no recall lines found in the input (usually the wrong unit or time range)
    2  --fail-over-empty-rate threshold breached (for cron/alerting)
"""
from __future__ import annotations

import argparse
import fileinput
import json
import re
import sys
from collections import defaultdict

# Anchored on the literal "recall " prefix the server emits. Kept as one regex
# so a malformed or partial line simply does not match rather than raising.
LINE_RE = re.compile(
    r"recall "
    r"endpoint=(?P<endpoint>\w+) "
    r"hybrid=(?P<hybrid>[01]) "
    r"returned=(?P<returned>\d+) "
    r"usable=(?P<usable>\d+) "
    r"top=(?P<top>[\d.]+|na) "
    r"median=(?P<median>[\d.]+|na) "
    r"empty=(?P<empty>[01])"
)


def _percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile over an already-sorted list.

    Nearest-rank (not interpolated) on purpose: it always returns a score that
    actually occurred, so a reported p50 can be traced back to a real query.
    Interpolation would invent values that no retrieval ever produced.

    Args:
        values: sorted ascending; may be empty.
        pct: 0.0-1.0.

    Returns:
        The value at the nearest rank, or None for empty input.
    """
    if not values:
        return None
    idx = min(len(values) - 1, int(round(pct * (len(values) - 1))))
    return values[idx]


def parse(lines) -> dict[tuple[str, str], list[dict]]:
    """Extract recall records, grouped by (endpoint, hybrid).

    The two dimensions are kept separate because pooling them hides
    regressions: the hybrid and vector-only arms have genuinely different score
    distributions, and /memory/context fires on every agent turn while
    /memory/search only fires when the model asks. Averaged together, a
    collapse in one is masked by volume in the other.

    Args:
        lines: any iterable of log lines; non-matching lines are ignored.

    Returns:
        Mapping of (endpoint, "hybrid"|"vector") -> list of parsed records.
    """
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for line in lines:
        m = LINE_RE.search(line)
        if not m:
            continue
        arm = "hybrid" if m["hybrid"] == "1" else "vector"
        groups[(m["endpoint"], arm)].append(
            {
                "returned": int(m["returned"]),
                "usable": int(m["usable"]),
                # "na" means no hit carried a score (all keyword-only, or no
                # hits at all). Distinct from 0.0, which is a real bad score.
                "top": None if m["top"] == "na" else float(m["top"]),
                "median": None if m["median"] == "na" else float(m["median"]),
                "empty": m["empty"] == "1",
            }
        )
    return groups


def summarize(records: list[dict]) -> dict:
    """Reduce one group's records to the watched scalars.

    Args:
        records: parsed records for a single (endpoint, arm) pair.

    Returns:
        queries:      how many retrievals in this group.
        empty_rate:   fraction that returned nothing usable. The headline
                      number — it counts turns where the agent had no memory.
        mean_usable:  average count of above-floor hits per retrieval.
        p50_top/p90_top: nearest-rank percentiles of the best score per query,
                      over queries that produced a score at all.
        scored:       how many queries contributed to the percentiles.
    """
    tops = sorted(r["top"] for r in records if r["top"] is not None)
    n = len(records)
    return {
        "queries": n,
        "empty_rate": round(sum(r["empty"] for r in records) / n, 4) if n else 0.0,
        "mean_usable": round(sum(r["usable"] for r in records) / n, 2) if n else 0.0,
        "p50_top": _percentile(tops, 0.50),
        "p90_top": _percentile(tops, 0.90),
        "scored": len(tops),
    }


def main() -> int:
    """CLI entry point. See module docstring for usage and exit codes."""
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("files", nargs="*", help="log files; omit to read stdin")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of a table")
    ap.add_argument(
        "--fail-over-empty-rate",
        type=float,
        default=None,
        metavar="RATE",
        help="exit 2 if any group's empty_rate exceeds RATE (e.g. 0.25); for cron alerting",
    )
    args = ap.parse_args()

    with fileinput.input(files=args.files or ("-",)) as stream:
        groups = parse(stream)

    if not groups:
        print(
            "no recall lines found — check the unit name and time range, and that "
            "SAGE_LOG_LEVEL is INFO or lower (empty-result lines are WARNING and "
            "always survive, so seeing none at all usually means the wrong input)",
            file=sys.stderr,
        )
        return 1

    report = {
        f"{endpoint}/{arm}": summarize(records)
        for (endpoint, arm), records in sorted(groups.items())
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        header = f"{'group':<18}{'queries':>8}{'empty':>8}{'usable':>8}{'p50':>8}{'p90':>8}"
        print(header)
        print("-" * len(header))
        for name, s in report.items():
            p50 = f"{s['p50_top']:.3f}" if s["p50_top"] is not None else "na"
            p90 = f"{s['p90_top']:.3f}" if s["p90_top"] is not None else "na"
            print(
                f"{name:<18}{s['queries']:>8}{s['empty_rate']:>8.1%}"
                f"{s['mean_usable']:>8.2f}{p50:>8}{p90:>8}"
            )

    if args.fail_over_empty_rate is not None:
        breached = [n for n, s in report.items() if s["empty_rate"] > args.fail_over_empty_rate]
        if breached:
            print(
                f"empty_rate above {args.fail_over_empty_rate} for: {', '.join(breached)}",
                file=sys.stderr,
            )
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
