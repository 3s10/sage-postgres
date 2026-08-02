"""R7-C1: layered /memory/context budgeting.

Unit tests are pure (no DB) — they exercise the three budget primitives
directly. Integration tests reuse the conftest fixtures and skip without
SAGE_TEST_DSN, like the rest of the suite.

Why the pure tests matter more than usual here: the budget is the only thing
standing between a caller and a multi-megabyte response, and the failure mode
is silent (an agent that answers with less memory than it should have). A DB
is not needed to prove the arithmetic, so it must not be needed to run these.
"""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

from sage_mcp_server import (  # noqa: E402
    CONTEXT_DEFAULT_BUDGET_CHARS,
    CONTEXT_LAYERS,
    CONTEXT_TRUNCATION_MARKER,
    ContextRequest,
    _budget_report,
    _fit_items,
    _fit_text,
    _item_chars,
)


def _fact(text: str, fid: str = "f1") -> dict:
    """One assembled fact item, shaped as memory_context emits it."""
    return {
        "fact_id": fid,
        "text": text,
        "distance": 0.1,
        "score": 0.9,
        "fact_type": "concept",
        "source": "test",
    }


class TestItemChars:
    def test_charges_only_named_text_keys(self):
        # ids/scores/enums are bounded and near-constant per item, so charging
        # them would add noise without changing any keep/drop decision.
        item = _fact("12345")
        assert _item_chars(item, ("text",)) == 5

    def test_sums_multiple_keys(self):
        topic = {"title": "abc", "summary": "de"}
        assert _item_chars(topic, ("title", "summary")) == 5

    def test_missing_and_none_keys_are_free(self):
        assert _item_chars({"title": None}, ("title", "summary")) == 0


class TestFitItems:
    def test_keeps_everything_under_budget(self):
        items = [_fact("aaa", "a"), _fact("bbb", "b")]
        kept, used, dropped = _fit_items(items, ("text",), 100)
        assert [k["fact_id"] for k in kept] == ["a", "b"]
        assert (used, dropped) == (6, 0)

    def test_drops_the_tail_not_the_head(self):
        # Input is ordered most-important-first, so the low-priority tail is
        # what must yield — this is what makes worst-ranked facts and oldest
        # messages the ones that disappear.
        items = [_fact("aaaa", "a"), _fact("bbbb", "b"), _fact("cccc", "c")]
        kept, used, dropped = _fit_items(items, ("text",), 9)
        assert [k["fact_id"] for k in kept] == ["a", "b"]
        assert (used, dropped) == (8, 1)

    def test_never_emits_a_partial_item(self):
        # Half a fact reads as complete to the model but may have lost its
        # qualifier, so an item that does not fit is dropped whole.
        kept, used, dropped = _fit_items([_fact("aaaaaaaaaa")], ("text",), 9)
        assert (kept, used, dropped) == ([], 0, 1)

    def test_zero_budget_drops_all(self):
        kept, used, dropped = _fit_items([_fact("a"), _fact("b")], ("text",), 0)
        assert (kept, used, dropped) == ([], 0, 2)

    def test_empty_input(self):
        assert _fit_items([], ("text",), 100) == ([], 0, 0)

    def test_infinite_budget_keeps_everything(self):
        # budget_chars=0 is the documented uncapped escape hatch; the endpoint
        # passes math.inf rather than branching.
        items = [_fact("x" * 10_000, str(i)) for i in range(5)]
        kept, _, dropped = _fit_items(items, ("text",), float("inf"))
        assert (len(kept), dropped) == (5, 0)


class TestFitText:
    def test_exact_fit_is_not_truncated(self):
        assert _fit_text("abcde", 5) == ("abcde", 5, False)

    def test_empty_text_is_free(self):
        assert _fit_text("", 100) == ("", 0, False)

    def test_truncates_with_marker_and_respects_ceiling(self):
        text, used, truncated = _fit_text("x" * 200, 50)
        assert truncated is True
        assert used <= 50 and len(text) == used
        assert text.endswith(CONTEXT_TRUNCATION_MARKER)

    def test_no_room_for_marker_returns_nothing(self):
        # A bare "…" is worse than an absent profile: it looks like content.
        text, used, truncated = _fit_text("x" * 200, len(CONTEXT_TRUNCATION_MARKER))
        assert (text, used, truncated) == ("", 0, True)


class TestBudgetReport:
    def test_omits_layers_that_dropped_nothing(self):
        # The common case is an empty dict, so a non-empty one is itself the
        # signal an operator greps for.
        report = _budget_report(8000, 120, {"facts": 0, "messages": 3, "topics": 0})
        assert report == {"limit_chars": 8000, "used_chars": 120, "dropped": {"messages": 3}}

    def test_clean_response_has_empty_dropped(self):
        assert _budget_report(8000, 10, {"facts": 0})["dropped"] == {}


class TestContextRequestModel:
    def test_defaults_preserve_the_pre_r7c1_call_shape(self):
        # A caller posting the old SearchRequest body must still validate.
        req = ContextRequest(embedding=[0.1] * 384)
        assert req.budget_chars == CONTEXT_DEFAULT_BUDGET_CHARS
        assert req.include_layers == list(CONTEXT_LAYERS)
        assert req.recent_messages == 20

    def test_rejects_unknown_layer(self):
        # "message" (singular) would otherwise silently return no history.
        with pytest.raises(ValueError, match="unknown layer"):
            ContextRequest(embedding=[0.1] * 384, include_layers=["message"])

    def test_rejects_empty_layer_list(self):
        with pytest.raises(ValueError):
            ContextRequest(embedding=[0.1] * 384, include_layers=[])

    def test_budget_chars_zero_is_allowed_as_uncapped(self):
        assert ContextRequest(embedding=[0.1] * 384, budget_chars=0).budget_chars == 0

    def test_recent_messages_capped_at_50(self):
        with pytest.raises(ValueError):
            ContextRequest(embedding=[0.1] * 384, recent_messages=51)


# ── Integration (requires SAGE_TEST_DSN / SAGE_SCHEMA_DSN; skips otherwise) ──


def _embedding(axis: int = 0) -> list[float]:
    vec = [0.0] * 384
    vec[axis] = 1.0
    return vec


def _context(client, auth_headers, **body):
    payload = {"embedding": _embedding(), "top_k": 5}
    payload.update(body)
    resp = client.post("/api/v1/memory/context", headers=auth_headers, json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_default_response_carries_all_four_layers(client, auth_headers):
    data = _context(client, auth_headers)
    for layer in CONTEXT_LAYERS:
        assert layer in data, f"missing layer {layer}"
    assert set(data["content_trust"]) == set(CONTEXT_LAYERS)
    assert data["budget"]["limit_chars"] == CONTEXT_DEFAULT_BUDGET_CHARS


def test_include_layers_omits_unrequested_layers(client, auth_headers):
    # Absent means "not requested"; budgeted-away shows up in budget.dropped.
    data = _context(client, auth_headers, include_layers=["facts"])
    assert "facts" in data
    assert "messages" not in data and "profile" not in data and "topics" not in data


def test_tiny_budget_reports_what_it_dropped(client, auth_headers):
    data = _context(client, auth_headers, budget_chars=1)
    assert data["budget"]["used_chars"] <= 1
    # Nothing is silently omitted: whatever existed and did not fit is counted.
    assert isinstance(data["budget"]["dropped"], dict)


def test_uncapped_budget_reports_zero_limit(client, auth_headers):
    data = _context(client, auth_headers, budget_chars=0)
    assert data["budget"]["limit_chars"] == 0


def test_unknown_layer_is_a_422(client, auth_headers):
    resp = client.post(
        "/api/v1/memory/context",
        headers=auth_headers,
        json={"embedding": _embedding(), "include_layers": ["nope"]},
    )
    assert resp.status_code == 422, resp.text
