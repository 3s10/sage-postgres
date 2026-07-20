#!/usr/bin/env python3
"""Retrieval quality harness for NapMem Phase 0+.

Usage:
  python scripts/eval_retrieval.py --base-url https://sage:8744 --api-key KEY \\
      [--golden scripts/golden_queries.jsonl] [--out results.json]

Computes hit@5, precision@5, MRR, and empty-correct rate per category.
Exit 0 always (report tool); CI gates read the summary line or JSON.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

try:
    import httpx
except ImportError:  # ponytail: dev extra only
    httpx = None  # type: ignore

from hermes_ingest import EmbeddingGenerator


@dataclass
class GoldenQuery:
    """One golden-set line: query + substrings a correct top-5 must contain."""
    query: str
    expect_substrings: list[str]
    category: str = "exact"
    notes: str = ""


@dataclass
class QueryResult:
    """Per-query evaluation outcome (hit, precision, MRR, empty-correct)."""
    query: GoldenQuery
    texts: list[str]
    latencies_ms: list[float]
    hit: bool
    precision_at_k: float
    reciprocal_rank: float
    empty_correct: bool | None


def load_golden(path: Path) -> list[GoldenQuery]:
    """Parse golden_queries.jsonl; blank lines and #-comments are skipped."""
    rows: list[GoldenQuery] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        obj = json.loads(line)
        rows.append(
            GoldenQuery(
                query=obj["query"],
                expect_substrings=obj.get("expect_substrings") or [],
                category=obj.get("category", "exact"),
                notes=obj.get("notes", ""),
            )
        )
    return rows


def _texts_match(texts: list[str], expect: list[str]) -> bool:
    """Hit test: every expected substring appears somewhere in the top-k
    (case-insensitive, across the concatenated texts).
    """
    if not expect:
        return True
    blob = "\n".join(texts).lower()
    return all(sub.lower() in blob for sub in expect)


def _precision_at_k(texts: list[str], expect: list[str], k: int = 5) -> float:
    """Fraction of top-k results individually containing all substrings."""
    if not expect:
        return 0.0
    hits = sum(1 for t in texts[:k] if all(sub.lower() in t.lower() for sub in expect))
    return hits / min(k, max(len(texts), 1))


def _reciprocal_rank(texts: list[str], expect: list[str]) -> float:
    """1/rank of the first fully-matching result, 0 when none match."""
    if not expect:
        return 0.0
    for i, t in enumerate(texts, start=1):
        if all(sub.lower() in t.lower() for sub in expect):
            return 1.0 / i
    return 0.0


def search_http(
    client: httpx.Client,
    base_url: str,
    api_key: str,
    query: str,
    embedding: list[float],
    top_k: int = 5,
    floor: float = 0.0,
) -> tuple[list[str], float]:
    """One /memory/search call mirroring the production client pipeline:
    sends query text (enables hybrid FTS) and applies the same similarity
    floor prefetch uses, so metrics measure what the agent actually sees.
    Pre-Phase-1 servers return no score field -> floor is a no-op (raw
    baseline behavior reproduced exactly).
    """
    t0 = time.perf_counter()
    resp = client.post(
        f"{base_url.rstrip('/')}/api/v1/memory/search",
        headers={"Authorization": f"Bearer {api_key}"},
        json={"query": query[:4096], "embedding": embedding, "top_k": top_k},
        timeout=60.0,
    )
    resp.raise_for_status()
    ms = (time.perf_counter() - t0) * 1000
    data = resp.json()
    # Mirror the client prefetch pipeline (Phase 1): drop results below the
    # similarity floor; keyword-only hybrid hits (score=None) are kept.
    # Pre-Phase-1 servers return no score field -> .get() yields None -> kept,
    # which reproduces the unfloored baseline behavior exactly.
    texts = [
        r.get("text", "")
        for r in data.get("results", [])
        if r.get("score") is None or r["score"] >= floor
    ]
    return texts, ms


def evaluate_query(
    gq: GoldenQuery,
    texts: list[str],
) -> QueryResult:
    """Score one query. Negative queries (no expected substrings) pass when
    the floored result set is empty — spurious hits are the failure.
    """
    negative = gq.category == "negative" or not gq.expect_substrings
    if negative:
        hit = len(texts) == 0 or not any(t.strip() for t in texts)
        empty_correct = hit
        prec = 1.0 if hit else 0.0
        rr = 0.0
    else:
        hit = _texts_match(texts[:5], gq.expect_substrings)
        prec = _precision_at_k(texts, gq.expect_substrings, 5)
        rr = _reciprocal_rank(texts, gq.expect_substrings)
        empty_correct = None
    return QueryResult(
        query=gq,
        texts=texts,
        latencies_ms=[],
        hit=hit,
        precision_at_k=prec,
        reciprocal_rank=rr,
        empty_correct=empty_correct,
    )


def summarize(results: list[QueryResult]) -> dict:
    """Aggregate per-category and overall metrics from individual results."""
    def agg(name: str, subset: list[QueryResult]) -> dict:
        """Metric rollup for one subset (n, hit@5, precision@5, MRR, empty-correct)."""
        if not subset:
            return {"n": 0}
        negs = [r for r in subset if r.empty_correct is not None]
        return {
            "n": len(subset),
            "hit_at_5": sum(1 for r in subset if r.hit) / len(subset),
            "precision_at_5": statistics.mean(r.precision_at_k for r in subset),
            "mrr": statistics.mean(r.reciprocal_rank for r in subset),
            "empty_correct_rate": (
                sum(1 for r in negs if r.empty_correct) / len(negs) if negs else None
            ),
        }

    by_cat: dict[str, list[QueryResult]] = {}
    for r in results:
        by_cat.setdefault(r.query.category, []).append(r)

    return {
        "overall": agg("overall", results),
        "by_category": {cat: agg(cat, rows) for cat, rows in sorted(by_cat.items())},
    }


def main() -> int:
    """CLI: run the golden set against a live server, print per-query PASS/
    FAIL + a diff-friendly summary line, optionally write JSON via --out.
    """
    parser = argparse.ArgumentParser(description="NapMem retrieval eval harness")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--api-key", required=True)
    parser.add_argument(
        "--golden",
        type=Path,
        default=ROOT / "scripts" / "golden_queries.jsonl",
    )
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument(
        "--floor",
        type=float,
        default=0.30,
        help="Similarity floor mirroring client prefetch (0 = raw server results)",
    )
    parser.add_argument("--no-embed", action="store_true", help="Skip embed (tests only)")
    args = parser.parse_args()

    if httpx is None:
        print("httpx required: pip install httpx", file=sys.stderr)
        return 2

    golden = load_golden(args.golden)
    if not golden:
        print("no golden queries loaded", file=sys.stderr)
        return 2

    embedder = None if args.no_embed else EmbeddingGenerator()
    results: list[QueryResult] = []
    latencies: list[float] = []

    with httpx.Client(verify=False) as client:
        for gq in golden:
            if embedder is not None:
                embedding = embedder.generate(gq.query)
            else:
                embedding = [0.0] * 384
            texts, ms = search_http(
                client, args.base_url, args.api_key, gq.query, embedding, args.top_k,
                floor=args.floor,
            )
            latencies.append(ms)
            qr = evaluate_query(gq, texts)
            qr.latencies_ms = [ms]
            results.append(qr)
            status = "PASS" if qr.hit else "FAIL"
            print(f"[{status}] {gq.category}: {gq.query[:60]!r}")

    summary = summarize(results)
    p50 = statistics.median(latencies) if latencies else 0.0
    p95 = (
        sorted(latencies)[int(len(latencies) * 0.95) - 1]
        if len(latencies) >= 2
        else (latencies[0] if latencies else 0.0)
    )
    hit = summary["overall"].get("hit_at_5", 0.0)
    n = summary["overall"].get("n", 0)
    print(
        f"hit@5={hit:.3f} n={n} p50={p50:.0f}ms p95={p95:.0f}ms "
        f"precision@5={summary['overall'].get('precision_at_5', 0):.3f} "
        f"mrr={summary['overall'].get('mrr', 0):.3f}"
    )

    payload = {
        "summary": summary,
        "latency_ms": {"p50": p50, "p95": p95},
        "queries": [
            {
                "query": r.query.query,
                "category": r.query.category,
                "hit": r.hit,
                "precision_at_5": r.precision_at_k,
                "reciprocal_rank": r.reciprocal_rank,
                "empty_correct": r.empty_correct,
            }
            for r in results
        ],
    }
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"wrote {args.out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
