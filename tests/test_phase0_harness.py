"""Unit tests for NapMem Phase 0 harness (no live server)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from eval_retrieval import GoldenQuery, evaluate_query, load_golden, summarize


def test_load_golden_skips_blanks(tmp_path: Path) -> None:
    p = tmp_path / "g.jsonl"
    p.write_text(
        '{"query": "a", "expect_substrings": ["x"]}\n\n{"query": "b", "expect_substrings": []}\n',
        encoding="utf-8",
    )
    rows = load_golden(p)
    assert len(rows) == 2
    assert rows[1].category == "exact"


def test_negative_query_empty_is_correct() -> None:
    gq = GoldenQuery("unknown pet?", [], category="negative")
    r = evaluate_query(gq, [])
    assert r.hit is True
    assert r.empty_correct is True


def test_hit_when_substrings_present() -> None:
    gq = GoldenQuery("postgres?", ["PostgreSQL"], category="exact")
    r = evaluate_query(gq, ["SAGE uses PostgreSQL for storage"])
    assert r.hit is True
    assert r.reciprocal_rank == 1.0


def test_miss_when_substring_absent() -> None:
    gq = GoldenQuery("postgres?", ["PostgreSQL"], category="exact")
    r = evaluate_query(gq, ["something else entirely"])
    assert r.hit is False


def test_summarize_by_category() -> None:
    pos = evaluate_query(
        GoldenQuery("q", ["a"], category="exact"),
        ["has a inside"],
    )
    neg = evaluate_query(GoldenQuery("q", [], category="negative"), ["noise"])
    s = summarize([pos, neg])
    assert s["overall"]["n"] == 2
    assert "exact" in s["by_category"]
    assert "negative" in s["by_category"]


def test_golden_queries_jsonl_valid() -> None:
    path = ROOT / "scripts" / "golden_queries.jsonl"
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        assert "query" in obj
        assert "category" in obj
