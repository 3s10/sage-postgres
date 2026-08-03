"""R7-C2: recall telemetry signal + log-line aggregation.

All pure — no DB, no server. Two halves that must agree on one thing: the log
line format. `_log_recall` writes it, `scripts/report_recall.py` reads it, and
`TestRoundTrip` at the bottom pins them together so a change to either side
that breaks the other fails here instead of silently producing empty reports
three weeks later.
"""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from report_recall import parse, summarize, _percentile  # noqa: E402
from sage_mcp_server import _log_recall, _recall_signal  # noqa: E402


def _hit(score: float | None) -> dict:
    """One result row as the endpoints shape it; score=None = keyword-only."""
    return {"id": "x", "text": "t", "score": score, "fact_type": "concept", "source": "s"}


class TestRecallSignal:
    def test_counts_and_percentiles_over_scored_hits(self):
        sig = _recall_signal([_hit(0.9), _hit(0.5), _hit(0.1)], floor=0.30)
        assert sig["returned"] == 3
        assert sig["usable"] == 2          # 0.9 and 0.5 clear the floor; 0.1 does not
        assert sig["top"] == 0.9
        assert sig["median"] == 0.5
        assert sig["empty"] is False

    def test_keyword_only_hits_are_usable_but_unscored(self):
        # An exact-term FTS match is evidence regardless of vector distance —
        # the same rule the Hermes client applies. Counting it as a zero would
        # manufacture a phantom regression in the score distribution.
        sig = _recall_signal([_hit(None), _hit(None)], floor=0.30)
        assert sig["usable"] == 2
        assert sig["top"] is None and sig["median"] is None
        assert sig["empty"] is False

    def test_mixed_arms(self):
        sig = _recall_signal([_hit(0.8), _hit(None), _hit(0.05)], floor=0.30)
        assert sig["usable"] == 2         # 0.8 + the keyword-only hit
        assert sig["top"] == 0.8
        # Median is over scored hits only — (0.8, 0.05), an even count, so
        # averaged. The keyword-only hit is deliberately not a third data
        # point; it has no score to contribute.
        assert sig["median"] == pytest.approx(0.425)
        assert sig["returned"] == 3

    def test_all_below_floor_is_empty(self):
        # The case that matters most: results came back, but the agent had
        # nothing usable to answer with.
        sig = _recall_signal([_hit(0.1), _hit(0.05)], floor=0.30)
        assert sig["empty"] is True and sig["usable"] == 0

    def test_no_hits_at_all_is_empty(self):
        sig = _recall_signal([], floor=0.30)
        assert sig == {"returned": 0, "usable": 0, "top": None, "median": None, "empty": True}

    def test_even_count_median_is_averaged(self):
        sig = _recall_signal([_hit(0.8), _hit(0.4)], floor=0.30)
        assert sig["median"] == pytest.approx(0.6)

    def test_floor_is_inclusive(self):
        assert _recall_signal([_hit(0.30)], floor=0.30)["usable"] == 1


class TestLogRecall:
    def test_empty_result_logs_at_warning(self, caplog):
        # Alerting hangs off this: an operator can watch only WARNING and still
        # catch every turn where memory came back empty.
        with caplog.at_level(logging.INFO, logger="sage"):
            _log_recall("context", _recall_signal([]), hybrid=False)
        assert caplog.records[-1].levelno == logging.WARNING

    def test_normal_result_logs_at_info(self, caplog):
        with caplog.at_level(logging.INFO, logger="sage"):
            _log_recall("search", _recall_signal([_hit(0.9)]), hybrid=True)
        assert caplog.records[-1].levelno == logging.INFO

    def test_line_contains_every_parsed_field(self, caplog):
        with caplog.at_level(logging.INFO, logger="sage"):
            _log_recall("search", _recall_signal([_hit(0.9)]), hybrid=True)
        msg = caplog.records[-1].getMessage()
        for key in ("endpoint=", "hybrid=", "returned=", "usable=", "top=", "median=", "empty="):
            assert key in msg, f"{key} missing from {msg!r}"

    def test_unscored_fields_render_as_na_not_none(self, caplog):
        # "None" would parse as a float failure; "na" is the documented sentinel.
        with caplog.at_level(logging.INFO, logger="sage"):
            _log_recall("search", _recall_signal([_hit(None)]), hybrid=False)
        assert "top=na median=na" in caplog.records[-1].getMessage()


class TestPercentile:
    def test_nearest_rank_returns_a_real_observation(self):
        # Never interpolates — a reported p50 must be traceable to a real query.
        assert _percentile([0.1, 0.2, 0.9], 0.5) == 0.2

    def test_empty_input(self):
        assert _percentile([], 0.5) is None

    def test_p90_of_single_value(self):
        assert _percentile([0.42], 0.9) == 0.42


class TestParseAndSummarize:
    LINES = [
        "2026-08-02 11:04:17 INFO [a1] recall endpoint=context hybrid=1 returned=5 usable=4 top=0.7912 median=0.5140 empty=0",
        "2026-08-02 11:04:19 WARNING [a2] recall endpoint=context hybrid=1 returned=2 usable=0 top=0.1000 median=0.1000 empty=1",
        "2026-08-02 11:05:01 INFO [a3] recall endpoint=search hybrid=0 returned=3 usable=3 top=0.6000 median=0.4000 empty=0",
        "2026-08-02 11:05:02 INFO [a4] unrelated log line that must be ignored",
    ]

    def test_groups_by_endpoint_and_arm(self):
        groups = parse(self.LINES)
        assert set(groups) == {("context", "hybrid"), ("search", "vector")}
        assert len(groups[("context", "hybrid")]) == 2

    def test_ignores_non_matching_lines(self):
        assert sum(len(v) for v in parse(self.LINES).values()) == 3

    def test_summarize_empty_rate(self):
        s = summarize(parse(self.LINES)[("context", "hybrid")])
        assert s["queries"] == 2
        assert s["empty_rate"] == 0.5
        assert s["mean_usable"] == 2.0

    def test_na_scores_are_excluded_from_percentiles(self):
        # "na" means no hit carried a score — distinct from 0.0, which is a
        # real (bad) score and must drag the distribution down.
        lines = [
            "recall endpoint=search hybrid=1 returned=1 usable=1 top=na median=na empty=0",
            "recall endpoint=search hybrid=1 returned=1 usable=1 top=0.5000 median=0.5000 empty=0",
        ]
        s = summarize(parse(lines)[("search", "hybrid")])
        assert s["queries"] == 2 and s["scored"] == 1
        assert s["p50_top"] == 0.5

    def test_empty_input_yields_no_groups(self):
        assert parse([]) == {}


class TestRoundTrip:
    """The emitter and the parser must agree on the format."""

    def test_emitted_line_parses_back_to_the_same_numbers(self, caplog):
        signal = _recall_signal([_hit(0.9), _hit(0.5), _hit(0.1)], floor=0.30)
        with caplog.at_level(logging.INFO, logger="sage"):
            _log_recall("context", signal, hybrid=True)

        parsed = parse([caplog.records[-1].getMessage()])
        assert list(parsed) == [("context", "hybrid")]
        record = parsed[("context", "hybrid")][0]
        assert record["returned"] == signal["returned"]
        assert record["usable"] == signal["usable"]
        assert record["top"] == pytest.approx(signal["top"], abs=1e-4)
        assert record["empty"] is signal["empty"]

    def test_empty_signal_round_trips(self, caplog):
        with caplog.at_level(logging.INFO, logger="sage"):
            _log_recall("search", _recall_signal([]), hybrid=False)
        record = parse([caplog.records[-1].getMessage()])[("search", "vector")][0]
        assert record["empty"] is True
        assert record["top"] is None and record["median"] is None
