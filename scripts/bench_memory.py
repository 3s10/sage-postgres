#!/usr/bin/env python3
"""Benchmark SAGE memory paths for NapMem Phase 0.

Modes:
  sql          — vector search via asyncpg (default, original behavior)
  http-search  — POST /api/v1/memory/search over HTTP
  prefetch     — embed + http-search + format (client prefetch simulation)
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "client" / "hermes" / "memory_provider"))

import asyncpg

try:
    import httpx
except ImportError:
    httpx = None

from hermes_ingest import EmbeddingGenerator

DSN = os.environ.get("SAGE_DSN", "postgresql://sage_app@localhost/sage")
DIM = 384
PREFETCH_TOTAL_BUDGET = 4000
PREFETCH_FACT_CAP = 200  # baseline: current 200-char truncation


def _percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile of a sample list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, int(len(ordered) * pct) - 1))
    return ordered[idx]


def _format_prefetch(results: list[dict]) -> str:
    """Reproduce the client's prefetch block formatting so the benchmark
    measures the full real pipeline, not just the HTTP call.
    """
    lines = ["## SAGE Memory Context\n"]
    remaining = PREFETCH_TOTAL_BUDGET
    for r in results:
        text = r.get("text", "")[:PREFETCH_FACT_CAP]
        if len(text) > remaining:
            break
        lines.append(f"- {text} (src: {r.get('source', 'unknown')})")
        remaining -= len(text)
    return "\n".join(lines)


async def bench_sql(iterations: int) -> list[float]:
    """Mode 'sql': vector search latency straight against Postgres (no HTTP)
    — isolates DB cost from server/network cost.
    """
    profile_id = str(uuid.uuid4())
    conn = await asyncpg.connect(DSN)
    fact_id = uuid.uuid4()
    embedding = [0.01] * DIM  # non-zero for cosine
    try:
        await conn.execute(
            "INSERT INTO facts (id, profile_id, fact_type, text, text_hash, source, confidence, metadata) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
            fact_id,
            profile_id,
            "concept",
            "benchmark fact",
            f"bench-{fact_id}",
            "bench",
            0.9,
            "{}",
        )
        await conn.execute(
            "INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version) "
            "VALUES ($1, $2, $3, $4)",
            fact_id,
            profile_id,
            embedding,
            "bench",
        )
        times: list[float] = []
        for _ in range(iterations):
            t0 = time.perf_counter()
            await conn.fetch(
                "SELECT f.id, fe.embedding <=> $3 AS distance FROM facts f "
                "JOIN fact_embeddings_384 fe ON f.id = fe.fact_id "
                "WHERE f.profile_id = $1 AND f.fact_type = $2 "
                "ORDER BY fe.embedding <=> $3 LIMIT 5",
                profile_id,
                "concept",
                embedding,
            )
            times.append((time.perf_counter() - t0) * 1000)
        return times
    finally:
        await conn.execute("DELETE FROM fact_embeddings_384 WHERE fact_id = $1", fact_id)
        await conn.execute("DELETE FROM facts WHERE id = $1", fact_id)
        await conn.close()


def bench_http_search(base_url: str, api_key: str, iterations: int) -> list[float]:
    """Mode 'http-search': /memory/search round-trips with a pre-computed
    embedding — isolates server+network cost from embed cost.
    """
    if httpx is None:
        raise RuntimeError("httpx required for HTTP modes")
    embedder = EmbeddingGenerator()
    query = "benchmark memory search latency"
    embedding = embedder.generate(query)
    times: list[float] = []
    with httpx.Client(verify=False, timeout=60.0) as client:
        for _ in range(iterations):
            t0 = time.perf_counter()
            resp = client.post(
                f"{base_url.rstrip('/')}/api/v1/memory/search",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"query": query, "embedding": embedding, "top_k": 5},
            )
            resp.raise_for_status()
            times.append((time.perf_counter() - t0) * 1000)
    return times


def bench_prefetch(base_url: str, api_key: str, iterations: int) -> list[float]:
    """Mode 'prefetch': embed + search + format per iteration — the full
    agent-visible latency, comparable to the Phase 0 baseline numbers.
    """
    if httpx is None:
        raise RuntimeError("httpx required for HTTP modes")
    embedder = EmbeddingGenerator()
    query = "benchmark prefetch latency"
    times: list[float] = []
    with httpx.Client(verify=False, timeout=60.0) as client:
        for _ in range(iterations):
            t0 = time.perf_counter()
            embedding = embedder.generate(query)
            resp = client.post(
                f"{base_url.rstrip('/')}/api/v1/memory/search",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"query": query, "embedding": embedding, "top_k": 5},
            )
            resp.raise_for_status()
            _format_prefetch(resp.json().get("results", []))
            times.append((time.perf_counter() - t0) * 1000)
    return times


def _print_stats(mode: str, times: list[float]) -> None:
    """Print p50/p95/mean for one benchmark series."""
    p50 = statistics.median(times)
    p95 = _percentile(times, 0.95)
    print(f"mode={mode} n={len(times)} p50_ms={p50:.3f} p95_ms={p95:.3f} mean_ms={statistics.mean(times):.3f}")


async def main() -> None:
    """CLI dispatcher over the three modes; reads sage.env for connection
    defaults so it runs identically on agent hosts and the SAGE host.
    """
    parser = argparse.ArgumentParser(description="Benchmark SAGE memory paths")
    parser.add_argument(
        "--mode",
        choices=("sql", "http-search", "prefetch"),
        default="sql",
    )
    parser.add_argument("--iterations", type=int, default=100)
    parser.add_argument("--base-url", default=os.environ.get("SAGE_BASE_URL", ""))
    parser.add_argument("--api-key", default=os.environ.get("SAGE_API_KEY", ""))
    args = parser.parse_args()

    if args.mode == "sql":
        times = await bench_sql(args.iterations)
    else:
        if not args.base_url or not args.api_key:
            print("--base-url and --api-key required for HTTP modes", file=sys.stderr)
            raise SystemExit(2)
        if args.mode == "http-search":
            times = bench_http_search(args.base_url, args.api_key, args.iterations)
        else:
            times = bench_prefetch(args.base_url, args.api_key, args.iterations)

    _print_stats(args.mode, times)


if __name__ == "__main__":
    asyncio.run(main())
