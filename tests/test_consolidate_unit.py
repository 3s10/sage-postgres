"""NapMem Phase 2b: pure-logic worker tests (no DB, no LLM, no network)."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

from sage_consolidate import Turn, _pair_turns, extract_records  # noqa: E402


def _row(mid, conv, role, content, ts):
    return {
        "id": mid,
        "conversation_id": conv,
        "role": role,
        "content": content,
        "created_at": datetime(2026, 7, 19, 12, 0, ts, tzinfo=timezone.utc),
    }


class TestPairTurns:
    def test_basic_pairing(self):
        rows = [
            _row("u1", "c1", "user", "hi", 0),
            _row("a1", "c1", "assistant", "hello", 1),
        ]
        turns = _pair_turns(rows)
        assert len(turns) == 1
        assert turns[0].user_msg_id == "u1" and turns[0].assistant_msg_id == "a1"

    def test_interleaved_conversations(self):
        rows = [
            _row("u1", "c1", "user", "q1", 0),
            _row("u2", "c2", "user", "q2", 1),
            _row("a2", "c2", "assistant", "r2", 2),
            _row("a1", "c1", "assistant", "r1", 3),
        ]
        turns = _pair_turns(rows)
        assert {(t.user_msg_id, t.assistant_msg_id) for t in turns} == {("u1", "a1"), ("u2", "a2")}

    def test_trailing_unpaired_user_deferred(self):
        rows = [
            _row("u1", "c1", "user", "q1", 0),
            _row("a1", "c1", "assistant", "r1", 1),
            _row("u2", "c1", "user", "q2 no reply yet", 2),
        ]
        assert len(_pair_turns(rows)) == 1

    def test_assistant_without_user_ignored(self):
        rows = [_row("a1", "c1", "assistant", "orphan", 0)]
        assert _pair_turns(rows) == []


def _turn(uid="u1", aid="a1"):
    return Turn(uid, aid, "user text", "assistant text",
                datetime(2026, 7, 19, tzinfo=timezone.utc))


class TestExtractValidation:
    def test_valid_record_kept(self):
        llm = lambda s, u: {"records": [
            {"type": "fact", "text": "SAGE runs on Postgres", "source_message_ids": ["u1"]}
        ]}
        out = extract_records(llm, [_turn()], [])
        assert out == [{"type": "fact", "text": "SAGE runs on Postgres", "source_message_ids": ["u1"]}]

    def test_bad_type_dropped(self):
        llm = lambda s, u: {"records": [
            {"type": "opinion", "text": "x", "source_message_ids": ["u1"]}
        ]}
        assert extract_records(llm, [_turn()], []) == []

    def test_foreign_message_id_dropped(self):
        llm = lambda s, u: {"records": [
            {"type": "fact", "text": "x", "source_message_ids": ["not-in-batch"]}
        ]}
        assert extract_records(llm, [_turn()], []) == []

    def test_partial_provenance_filtered(self):
        llm = lambda s, u: {"records": [
            {"type": "event", "text": "x", "source_message_ids": ["u1", "bogus"]}
        ]}
        out = extract_records(llm, [_turn()], [])
        assert out[0]["source_message_ids"] == ["u1"]

    def test_oversized_text_dropped(self):
        llm = lambda s, u: {"records": [
            {"type": "fact", "text": "x" * 2000, "source_message_ids": ["u1"]}
        ]}
        assert extract_records(llm, [_turn()], []) == []

    def test_empty_and_malformed_tolerated(self):
        assert extract_records(lambda s, u: {"records": []}, [_turn()], []) == []
        assert extract_records(lambda s, u: {"nonsense": True}, [_turn()], []) == []
        assert extract_records(lambda s, u: {"records": ["not-a-dict"]}, [_turn()], []) == []

    def test_recent_records_passed_to_prompt(self):
        seen = {}
        def llm(system, user):
            seen["user"] = user
            return {"records": []}
        extract_records(llm, [_turn()], ["known fact one"])
        assert "known fact one" in seen["user"]


class TestCheckpointCursor:
    def test_last_turn_tiebreak_by_assistant_msg_id(self):
        import uuid as uuid_mod
        from sage_consolidate import Turn

        ts = datetime(2026, 7, 19, 12, 0, 0, tzinfo=timezone.utc)
        batch = [
            Turn("u1", "00000000-0000-4000-8000-000000000001", "a", "b", ts),
            Turn("u2", "00000000-0000-4000-8000-000000000002", "c", "d", ts),
        ]
        last = max(batch, key=lambda t: (t.created_at, uuid_mod.UUID(t.assistant_msg_id)))
        assert last.assistant_msg_id == "00000000-0000-4000-8000-000000000002"


@pytest.mark.asyncio
async def test_reconcile_returns_deferred_when_llm_fails(monkeypatch):
    from unittest.mock import MagicMock

    from sage_consolidate import reconcile_record
    from sage_llm import LlmError

    async def fake_similar(*_args, **_kwargs):
        return [{"id": "old-id", "similarity": 0.9, "text": "existing", "source_message_ids": []}]

    monkeypatch.setattr("sage_consolidate._similar_active", fake_similar)

    def llm_fail(*_args, **_kwargs):
        raise LlmError("down")

    embedder = MagicMock()
    embedder.generate.return_value = [0.1] * 384

    action = await reconcile_record(
        MagicMock(), llm_fail, embedder, "profile-id",
        {"type": "fact", "text": "new fact", "source_message_ids": ["u1"]},
    )
    assert action == "deferred"


<<<<<<< HEAD
def test_batch_deferred_is_rollback_signal():
    from sage_consolidate import _BatchDeferred

    assert issubclass(_BatchDeferred, Exception)
=======
@pytest.mark.asyncio
async def test_reconcile_malformed_update_skips_not_stores(monkeypatch):
    from unittest.mock import MagicMock

    from sage_consolidate import reconcile_record

    store_calls: list[int] = []

    async def fake_store(*_args, **_kwargs):
        store_calls.append(1)
        return "new-id"

    async def fake_similar(*_args, **_kwargs):
        return [{"id": "old-id", "similarity": 0.9, "text": "existing", "source_message_ids": []}]

    monkeypatch.setattr("sage_consolidate._store_record", fake_store)
    monkeypatch.setattr("sage_consolidate._similar_active", fake_similar)

    llm = lambda s, u: {"action": "update"}
    embedder = MagicMock()
    embedder.generate.return_value = [0.1] * 384

    action = await reconcile_record(
        MagicMock(), llm, embedder, "profile-id",
        {"type": "fact", "text": "new fact", "source_message_ids": ["u1"]},
    )
    assert action == "skipped"
    assert store_calls == []


@pytest.mark.asyncio
async def test_reconcile_unknown_action_skips_not_stores(monkeypatch):
    from unittest.mock import MagicMock

    from sage_consolidate import reconcile_record

    store_calls: list[int] = []

    async def fake_store(*_args, **_kwargs):
        store_calls.append(1)
        return "new-id"

    async def fake_similar(*_args, **_kwargs):
        return [{"id": "old-id", "similarity": 0.9, "text": "existing", "source_message_ids": []}]

    monkeypatch.setattr("sage_consolidate._store_record", fake_store)
    monkeypatch.setattr("sage_consolidate._similar_active", fake_similar)

    llm = lambda s, u: {"action": "destroy"}
    embedder = MagicMock()
    embedder.generate.return_value = [0.1] * 384

    action = await reconcile_record(
        MagicMock(), llm, embedder, "profile-id",
        {"type": "fact", "text": "new fact", "source_message_ids": ["u1"]},
    )
    assert action == "skipped"
    assert store_calls == []
>>>>>>> origin/main
