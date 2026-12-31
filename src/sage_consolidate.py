"""SAGE consolidation worker (NapMem Phase 2b).

Reads new episodic messages per profile, extracts typed memory records via a
local LLM (Lemonade), reconciles them against existing facts
(store / skip / update / merge), and stores them with provenance links back
to the source messages.

Never runs in any request path. Safe to kill at any moment: the checkpoint
advances in the same transaction as the writes it describes, and re-extracted
duplicates reconcile to `skip`.

Run:
  python -m sage_consolidate --once             # one cycle (cron / testing)
  python -m sage_consolidate                    # loop every SAGE_CONSOLIDATE_INTERVAL s
  python -m sage_consolidate --profile <uuid>   # single profile (debugging)

Env: SAGE_DSN (worker uses the app role; RLS context is set per profile),
     SAGE_LLM_URL, SAGE_LLM_MODEL, SAGE_CONSOLIDATE_INTERVAL (default 300).
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import asyncpg
from pgvector.asyncpg import register_vector

from hermes_ingest import EmbeddingGenerator, _profile_lock_key
from sage_db import set_tenant
from sage_guard import guard_text
from sage_llm import LlmError, chat_json

logger = logging.getLogger("sage_consolidate")


class _BatchDeferred(Exception):
    """Rollback the current reconcile batch without advancing the checkpoint."""


TURN_BATCH_SIZE = 5            # paper's steady-state flush size
RECENT_RECORDS_FOR_CONTEXT = 10
SIMILAR_TOP_K = 5              # reconciliation candidate pool
SIMILARITY_FLOOR = 0.55        # below this, skip the LLM and just store
MAX_BATCHES_PER_CYCLE = 20     # bound one cycle; leftovers next cycle
MIN_TURN_AGE_S = 60            # never consume a possibly mid-flight exchange
RECORD_TYPES = {"fact", "event", "preference", "instruction"}
MAX_RECORD_CHARS = 1000

EXTRACTION_SYSTEM = """You extract long-term memory records from conversation turns between a user and an AI agent.

Record types (choose exactly one per record):
- fact: a stable fact about the user, their systems, or their world.
- event: something that happened, tied to a time. Events are NOT preferences.
- preference: a durable like/dislike/way-of-working. NEVER infer a preference from a single event.
- instruction: a standing directive the user gave the agent.

Rules:
- Each record must be self-contained (readable without the conversation), at most 400 characters.
- Cite the message ids the record came from in source_message_ids.
- Do not re-extract information listed under "Already known".
- Most turns contain nothing worth remembering long-term. If so, return an empty list.

Output ONLY a JSON object: {"records": [{"type": "...", "text": "...", "source_message_ids": ["..."]}]}"""

RECONCILE_SYSTEM = """You reconcile a newly extracted memory record against similar existing records.

Choose exactly one action:
- store: genuinely new information. DEFAULT when unsure.
- skip: duplicate of an existing candidate; nothing new.
- update: a candidate is now outdated; the new record replaces it.
- merge: the new record and one candidate are fragments of the same fact; provide merged_text (<= 400 chars).

Output ONLY a JSON object: {"action": "store|skip|update|merge", "target_id": "<candidate id or omit>", "merged_text": "<only for merge>"}"""


@dataclass
class Turn:
    """One paired user->assistant exchange from the episodic store."""
    user_msg_id: str
    assistant_msg_id: str
    user_text: str
    assistant_text: str
    created_at: datetime


@dataclass
class CycleStats:
    """Counters for one consolidation cycle, logged per profile."""
    turns: int = 0
    extracted: int = 0
    actions: dict = field(default_factory=lambda: {
        "stored": 0, "skipped": 0, "updated": 0, "merged": 0, "deferred": 0,
    })
    errors: int = 0


async def _load_checkpoint(conn: asyncpg.Connection, profile_id: str) -> tuple[datetime, uuid.UUID]:
    """Read (create if absent) this profile's resume cursor.
    
    Composite (created_at, message_id) keyset cursor — the id breaks ties
    within one timestamp so same-instant messages are never skipped (I1).
    """
    await conn.execute(
        "INSERT INTO consolidation_state (profile_id) VALUES ($1) ON CONFLICT DO NOTHING",
        profile_id,
    )
    row = await conn.fetchrow(
        "SELECT last_message_created_at, last_message_id FROM consolidation_state WHERE profile_id = $1",
        profile_id,
    )
    since_id = row["last_message_id"] if row and row["last_message_id"] else uuid.UUID(int=0)
    since_ts = row["last_message_created_at"] if row else datetime.fromtimestamp(0, tz=timezone.utc)
    return since_ts, since_id


async def _fetch_new_turns(
    conn: asyncpg.Connection,
    profile_id: str,
    since: datetime,
    since_id: uuid.UUID,
) -> list[Turn]:
    """Pair consecutive user->assistant messages per conversation.

    Unpaired trailing user messages are deferred (the reply may not be written
    yet), as is anything younger than MIN_TURN_AGE_S."""
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=MIN_TURN_AGE_S)
    rows = await conn.fetch(
        """
        SELECT m.id, m.conversation_id, m.role, m.content, m.created_at
        FROM messages m
        WHERE m.profile_id = $1
          AND (m.created_at > $2 OR (m.created_at = $2 AND m.id > $3))
          AND m.created_at < $4
          AND m.role IN ('user', 'assistant') AND m.content IS NOT NULL
        ORDER BY m.conversation_id, m.created_at, m.id
        LIMIT $5
        """,
        profile_id, since, since_id, cutoff, TURN_BATCH_SIZE * MAX_BATCHES_PER_CYCLE * 2,
    )
    return _pair_turns(rows)


def _pair_turns(rows) -> list[Turn]:
    """Pure pairing logic over (id, conversation_id, role, content, created_at)
    rows ordered by conversation, time. Unit-tested without a database."""
    turns: list[Turn] = []
    pending: dict = {}  # conversation_id -> pending user row
    for r in rows:
        if r["role"] == "user":
            pending[r["conversation_id"]] = r
        else:
            u = pending.pop(r["conversation_id"], None)
            if u is not None:
                turns.append(Turn(
                    user_msg_id=str(u["id"]),
                    assistant_msg_id=str(r["id"]),
                    user_text=u["content"],
                    assistant_text=r["content"],
                    created_at=r["created_at"],
                ))
    turns.sort(key=lambda t: t.created_at)
    return turns


async def _recent_records(conn: asyncpg.Connection, profile_id: str) -> list[str]:
    """Latest typed facts, fed to the extractor as 'already known — do not
    re-extract' context (the cheap half of deduplication).
    """
    rows = await conn.fetch(
        """
        SELECT text FROM facts
        WHERE profile_id = $1 AND status = 'active'
          AND fact_type IN ('fact', 'event', 'preference', 'instruction')
        ORDER BY created_at DESC LIMIT $2
        """,
        profile_id, RECENT_RECORDS_FOR_CONTEXT,
    )
    return [r["text"] for r in rows]


def extract_records(llm, turns: list[Turn], recent: list[str]) -> list[dict]:
    """One LLM call per batch; code-side validation of every record."""
    valid_ids = {t.user_msg_id for t in turns} | {t.assistant_msg_id for t in turns}
    lines = []
    for t in turns:
        lines.append(f"[user msg {t.user_msg_id}] {t.user_text}")
        lines.append(f"[assistant msg {t.assistant_msg_id}] {t.assistant_text}")
    user_prompt = "Conversation turns:\n" + "\n".join(lines)
    if recent:
        user_prompt += "\n\nAlready known (do not re-extract):\n" + "\n".join(f"- {r}" for r in recent)

    out = llm(EXTRACTION_SYSTEM, user_prompt)
    records = out.get("records", []) if isinstance(out, dict) else []
    kept = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        rtype = rec.get("type")
        text = (rec.get("text") or "").strip()
        src = rec.get("source_message_ids") or []
        if rtype not in RECORD_TYPES or not text or len(text) > MAX_RECORD_CHARS:
            logger.warning("dropped record (bad type/text): %.80s", text)
            continue
        src = [s for s in src if s in valid_ids]
        if not src:
            logger.warning("dropped record (no valid provenance): %.80s", text)
            continue
        kept.append({"type": rtype, "text": text, "source_message_ids": src})
    return kept


async def _similar_active(conn: asyncpg.Connection, profile_id: str, fact_type: str, embedding) -> list[dict]:
    """Top-K active same-type facts by cosine similarity: the candidate pool
    for reconciliation. Similarity = 1 - pgvector cosine distance.
    """
    rows = await conn.fetch(
        """
        SELECT f.id, f.text, f.source_message_ids, fe.embedding <=> $1 AS distance
        FROM facts f
        JOIN fact_embeddings_384 fe ON f.id = fe.fact_id
        WHERE f.profile_id = $2 AND f.status = 'active' AND fe.active
          AND f.fact_type = $3
        ORDER BY fe.embedding <=> $1
        LIMIT $4
        """,
        embedding, profile_id, fact_type, SIMILAR_TOP_K,
    )
    return [
        {
            "id": str(r["id"]),
            "text": r["text"],
            "source_message_ids": [str(x) for x in (r["source_message_ids"] or [])],
            "similarity": max(0.0, 1.0 - float(r["distance"])),
        }
        for r in rows
    ]


async def _store_record(
    conn: asyncpg.Connection,
    profile_id: str,
    text: str,
    fact_type: str,
    source_message_ids: list[str],
    embedding,
) -> str:
    """Insert fact + embedding, mirroring the hermes_ingest upsert shape.
    Returns the surviving fact id (pre-existing on text_hash conflict)."""
    text = guard_text(text, field="text")
    text_hash = hashlib.sha256(text.lower().strip().encode()).hexdigest()
    new_id = str(uuid.uuid4())
    await conn.execute(
        """
        INSERT INTO facts (id, profile_id, fact_type, text, text_hash, source,
                           confidence, metadata, source_message_ids)
        VALUES ($1, $2, $3, $4, $5, 'consolidator', 1.0, '{}', $6::uuid[])
        ON CONFLICT (profile_id, text_hash) DO UPDATE SET
            source_message_ids = EXCLUDED.source_message_ids,
            updated_at = NOW()
        """,
        new_id, profile_id, fact_type, text, text_hash,
        [uuid.UUID(s) for s in source_message_ids],
    )
    fact_id = await conn.fetchval(
        "SELECT id FROM facts WHERE profile_id = $1 AND text_hash = $2",
        profile_id, text_hash,
    )
    await conn.execute(
        """
        INSERT INTO fact_embeddings_384 (fact_id, profile_id, embedding, model_version)
        VALUES ($1, $2, $3, 'all-MiniLM-L6-v2')
        ON CONFLICT (fact_id, profile_id) DO UPDATE SET
            embedding = EXCLUDED.embedding, updated_at = NOW()
        """,
        fact_id, profile_id, embedding,
    )
    return str(fact_id)


async def _supersede(conn: asyncpg.Connection, profile_id: str, old_id: str, new_id: str) -> None:
    """Mark old_id superseded by new_id. Never deletes — superseded facts
    drop out of retrieval (status filter) but stay inspectable by id.
    """
    await conn.execute(
        "UPDATE facts SET status = 'superseded', superseded_by = $1, updated_at = NOW() "
        "WHERE id = $2 AND profile_id = $3",
        uuid.UUID(new_id), uuid.UUID(old_id), profile_id,
    )


async def reconcile_record(conn, llm, embedder, profile_id: str, record: dict) -> str:
    """Returns the action taken: stored | skipped | updated | merged."""
    embedding = embedder.generate(record["text"])
    candidates = await _similar_active(conn, profile_id, record["type"], embedding)

    # Fast path: nothing similar enough to bother the LLM.
    if not candidates or candidates[0]["similarity"] < SIMILARITY_FLOOR:
        await _store_record(conn, profile_id, record["text"], record["type"],
                            record["source_message_ids"], embedding)
        return "stored"

    cand_lines = "\n".join(
        f'- id {c["id"]} (similarity {c["similarity"]:.2f}): {c["text"]}' for c in candidates
    )
    try:
        verdict = llm(
            RECONCILE_SYSTEM,
            f'New record ({record["type"]}): {record["text"]}\n\nExisting candidates:\n{cand_lines}',
        )
    except LlmError as exc:
        logger.warning("reconcile LLM failed (%s); deferring batch", exc)
        return "deferred"

    action = verdict.get("action") if isinstance(verdict, dict) else None
    target = next((c for c in candidates if c["id"] == str(verdict.get("target_id", ""))), None) \
        if isinstance(verdict, dict) else None

    # The LLM proposes; the code disposes. Malformed verdicts skip — never store
    # duplicates when update/merge targets are missing or invalid (R3-R1).
    if action == "skip":
        if target:
            return "skipped"
        logger.warning("skip without resolvable target_id; not storing duplicate")
        return "skipped"
    if action == "update":
        if target:
            new_id = await _store_record(conn, profile_id, record["text"], record["type"],
                                         record["source_message_ids"], embedding)
            if new_id != target["id"]:
                await _supersede(conn, profile_id, target["id"], new_id)
            return "updated"
        logger.warning("update without resolvable target_id; skipping duplicate")
        return "skipped"
    if action == "merge":
        merged_text = (verdict.get("merged_text") or "").strip()
        if target and merged_text and len(merged_text) <= MAX_RECORD_CHARS:
            merged_src = sorted(set(record["source_message_ids"]) | set(target["source_message_ids"]))
            new_id = await _store_record(conn, profile_id, merged_text, record["type"],
                                         merged_src, embedder.generate(merged_text))
            if new_id != target["id"]:
                await _supersede(conn, profile_id, target["id"], new_id)
            return "merged"
        logger.warning("merge without valid target_id/merged_text; skipping duplicate")
        return "skipped"
    if action not in (None, "store"):
        logger.warning("malformed reconcile verdict %r; skipping duplicate", action)
        return "skipped"
    await _store_record(conn, profile_id, record["text"], record["type"],
                        record["source_message_ids"], embedding)
    return "stored"


# ── Phase 3: upper pyramid (topic tracks + profile doc) ────────────────────

TOPIC_UPDATE_THRESHOLD = 20    # paper's trigger: records since last track round
PROFILE_UPDATE_THRESHOLD = 50  # paper's trigger: records since last doc refresh
MAX_ACTIVE_TRACKS = 20         # ponytail: cap enforced here, not in the DB
MAX_NARRATIVE_CHARS = 4000
PROFILE_DOC_BUDGET = 2000      # goes into EVERY prompt of EVERY agent

TOPIC_SYSTEM = """You maintain topic tracks: evolving narratives about recurring topics in a user's life and work.

Given existing tracks (id/title/summary) and new memory records (id/type/text), return operations:
- assign: attach records to an existing track.
- create: start a new track (title, 1-3 sentence summary, narrative, record_ids).
- revise: rewrite a track's summary and/or narrative to absorb its assigned records.
- merge: fold one track into another.

Rules: at most 20 active tracks (merge or decline to create beyond that); narratives <= 4000 chars; a record goes to at most one track; leave records unassigned when nothing fits and they don't warrant a new track.

Output ONLY JSON: {"ops": [{"op": "assign", "track_id": "...", "record_ids": ["..."]}, {"op": "create", "title": "...", "summary": "...", "narrative": "...", "record_ids": ["..."]}, {"op": "revise", "track_id": "...", "summary": "...", "narrative": "..."}, {"op": "merge", "from_track_id": "...", "into_track_id": "..."}]}"""

PROFILE_SYSTEM = """Revise the user profile document. It is injected into every agent's system prompt, so include ONLY stable, broadly useful information: who the user is, durable preferences, standing instructions, active long-term projects.

Exclude: session-specific details, one-off events, speculation.
Hard budget: 2000 characters.

Output ONLY JSON: {"profile_doc": "..."}"""


def _truncate_sentence(text: str, limit: int) -> str:
    """Cap text at limit, preferring the last sentence boundary past the
    halfway point so truncation reads clean rather than mid-word.
    """
    if len(text) <= limit:
        return text
    cut = text[:limit]
    dot = cut.rfind(". ")
    return cut[: dot + 1] if dot > limit // 2 else cut


async def update_topic_tracks(conn, llm, profile_id: str) -> dict:
    """One LLM-driven editing round. Single transaction; one bad op is
    skipped, never aborts the round."""
    tracks = await conn.fetch(
        "SELECT id, title, summary FROM topic_tracks "
        "WHERE profile_id = $1 AND status = 'active'",
        profile_id,
    )
    state_updated = await conn.fetchval(
        "SELECT updated_at FROM consolidation_state WHERE profile_id = $1", profile_id
    )
    records = await conn.fetch(
        """
        SELECT id, fact_type, text FROM facts
        WHERE profile_id = $1 AND status = 'active'
          AND fact_type IN ('fact', 'event', 'preference', 'instruction')
          AND created_at > COALESCE($2, 'epoch'::timestamptz) - INTERVAL '1 hour'
        ORDER BY created_at DESC LIMIT 60
        """,
        profile_id, state_updated,
    )
    if not records:
        return {"skipped": "no records"}

    track_lines = "\n".join(f'- id {r["id"]}: {r["title"]} — {r["summary"]}' for r in tracks) or "(none)"
    record_lines = "\n".join(f'- id {r["id"]} [{r["fact_type"]}]: {r["text"]}' for r in records)
    try:
        out = llm(TOPIC_SYSTEM, f"Existing tracks:\n{track_lines}\n\nNew records:\n{record_lines}")
    except LlmError as exc:
        logger.warning("topic update LLM failed: %s", exc)
        return {"error": str(exc)}

    track_ids = {str(r["id"]) for r in tracks}
    record_ids = {str(r["id"]) for r in records}
    active_count = len(tracks)
    stats = {"assigned": 0, "created": 0, "revised": 0, "merged": 0, "skipped_ops": 0}

    for op in (out.get("ops", []) if isinstance(out, dict) else []):
        if not isinstance(op, dict):
            stats["skipped_ops"] += 1
            continue
        kind = op.get("op")
        try:
            if kind == "assign" and op.get("track_id") in track_ids:
                ids = [uuid.UUID(r) for r in dict.fromkeys(op.get("record_ids", [])) if r in record_ids]
                if ids:
                    await conn.execute(
                        """
                        UPDATE topic_tracks SET record_ids = (
                            SELECT ARRAY(SELECT DISTINCT e FROM unnest(record_ids || $1::uuid[]) AS e)
                        ), updated_at = NOW() WHERE id = $2 AND profile_id = $3
                        """,
                        ids, uuid.UUID(op["track_id"]), profile_id,
                    )
                    stats["assigned"] += 1
                    continue
            elif kind == "create":
                if active_count >= MAX_ACTIVE_TRACKS:
                    logger.warning("track cap reached; create declined: %.60s", op.get("title", ""))
                    stats["skipped_ops"] += 1
                    continue
                title = (op.get("title") or "").strip()
                if title:
                    ids = [uuid.UUID(r) for r in dict.fromkeys(op.get("record_ids", [])) if r in record_ids]
                    await conn.execute(
                        "INSERT INTO topic_tracks (profile_id, title, summary, narrative, record_ids) "
                        "VALUES ($1, $2, $3, $4, $5::uuid[])",
                        profile_id, title[:200],
                        guard_text((op.get("summary") or "")[:600], field="summary"),
                        guard_text(_truncate_sentence(op.get("narrative") or "", MAX_NARRATIVE_CHARS), field="narrative"),
                        ids,
                    )
                    active_count += 1
                    stats["created"] += 1
                    continue
            elif kind == "revise" and op.get("track_id") in track_ids:
                await conn.execute(
                    "UPDATE topic_tracks SET summary = COALESCE(NULLIF($1, ''), summary), "
                    "narrative = COALESCE(NULLIF($2, ''), narrative), updated_at = NOW() "
                    "WHERE id = $3 AND profile_id = $4",
                    guard_text((op.get("summary") or "")[:600], field="summary"),
                    guard_text(_truncate_sentence(op.get("narrative") or "", MAX_NARRATIVE_CHARS), field="narrative"),
                    uuid.UUID(op["track_id"]), profile_id,
                )
                stats["revised"] += 1
                continue
            elif kind == "merge" and op.get("from_track_id") in track_ids and op.get("into_track_id") in track_ids \
                    and op["from_track_id"] != op["into_track_id"]:
                await conn.execute(
                    """
                    UPDATE topic_tracks t SET record_ids = (
                        SELECT ARRAY(SELECT DISTINCT e FROM unnest(t.record_ids || s.record_ids) AS e)
                    ), updated_at = NOW()
                    FROM topic_tracks s
                    WHERE t.id = $1 AND s.id = $2 AND t.profile_id = $3 AND s.profile_id = $3
                    """,
                    uuid.UUID(op["into_track_id"]), uuid.UUID(op["from_track_id"]), profile_id,
                )
                await conn.execute(
                    "UPDATE topic_tracks SET status = 'merged', merged_into = $1, updated_at = NOW() "
                    "WHERE id = $2 AND profile_id = $3",
                    uuid.UUID(op["into_track_id"]), uuid.UUID(op["from_track_id"]), profile_id,
                )
                active_count -= 1
                stats["merged"] += 1
                continue
        except Exception as exc:  # one bad op never aborts the round
            logger.warning("topic op %r failed: %s", kind, exc)
        stats["skipped_ops"] += 1
    return stats


async def refresh_profile_doc(conn, llm, profile_id: str) -> bool:
    """Failed refresh keeps the old doc — same policy as the paper."""
    current = await conn.fetchval(
        "SELECT profile_doc FROM profiles WHERE id = $1", profile_id
    ) or ""
    tracks = await conn.fetch(
        "SELECT title, summary FROM topic_tracks WHERE profile_id = $1 AND status = 'active'",
        profile_id,
    )
    records = await conn.fetch(
        """
        SELECT fact_type, text FROM facts
        WHERE profile_id = $1 AND status = 'active'
          AND fact_type IN ('preference', 'instruction', 'fact')
        ORDER BY created_at DESC LIMIT 30
        """,
        profile_id,
    )
    track_lines = "\n".join(f'- {r["title"]}: {r["summary"]}' for r in tracks) or "(none)"
    record_lines = "\n".join(f'- [{r["fact_type"]}] {r["text"]}' for r in records) or "(none)"
    try:
        out = llm(
            PROFILE_SYSTEM,
            f"Current profile doc:\n{current or '(empty)'}\n\nActive topic tracks:\n{track_lines}"
            f"\n\nRecent durable records:\n{record_lines}",
        )
    except LlmError as exc:
        logger.warning("profile refresh LLM failed; keeping old doc: %s", exc)
        return False
    doc = (out.get("profile_doc") or "").strip() if isinstance(out, dict) else ""
    if not doc:
        logger.warning("profile refresh returned empty; keeping old doc")
        return False
    doc = guard_text(_truncate_sentence(doc, PROFILE_DOC_BUDGET), field="profile_doc")
    await conn.execute(
        "UPDATE profiles SET profile_doc = $1, profile_doc_updated_at = NOW() WHERE id = $2",
        doc, profile_id,
    )
    return True


async def _maybe_update_upper_layers(conn, llm, profile_id: str) -> None:
    """Phase 3 triggers, run after the batch loop under the profile lock."""
    row = await conn.fetchrow(
        "SELECT records_since_topic_update, records_since_profile_update "
        "FROM consolidation_state WHERE profile_id = $1",
        profile_id,
    )
    if row is None:
        return
    if row["records_since_topic_update"] >= TOPIC_UPDATE_THRESHOLD:
        async with conn.transaction():
            await set_tenant(conn, profile_id)
            result = await update_topic_tracks(conn, llm, profile_id)
            if "error" not in result:
                await conn.execute(
                    "UPDATE consolidation_state SET records_since_topic_update = 0, "
                    "updated_at = NOW() WHERE profile_id = $1",
                    profile_id,
                )
        logger.info("profile %s topic tracks: %s", profile_id, result)
    if row["records_since_profile_update"] >= PROFILE_UPDATE_THRESHOLD:
        async with conn.transaction():
            await set_tenant(conn, profile_id)
            updated = await refresh_profile_doc(conn, llm, profile_id)
            if updated:
                await conn.execute(
                    "UPDATE consolidation_state SET records_since_profile_update = 0, "
                    "updated_at = NOW() WHERE profile_id = $1",
                    profile_id,
                )


async def consolidate_profile_once(conn, profile_id: str, llm, embedder) -> dict:
    """One cycle for one profile. LLM extraction runs outside the profile lock;
    reconcile + checkpoint advance hold the lock only per batch (R3-P2)."""
    stats = CycleStats()
    lock_key = _profile_lock_key(profile_id)

    async with conn.transaction():
        await set_tenant(conn, profile_id)
        since_ts, since_id = await _load_checkpoint(conn, profile_id)
        turns = await _fetch_new_turns(conn, profile_id, since_ts, since_id)
        recent = await _recent_records(conn, profile_id)

    for i in range(0, min(len(turns), TURN_BATCH_SIZE * MAX_BATCHES_PER_CYCLE), TURN_BATCH_SIZE):
        batch = turns[i:i + TURN_BATCH_SIZE]
        try:
            records = extract_records(llm, batch, recent)
        except LlmError as exc:
            logger.warning("extraction failed, batch deferred: %s", exc)
            stats.errors += 1
            break

        got_lock = await conn.fetchval("SELECT pg_try_advisory_lock($1)", lock_key)
        if not got_lock:
            logger.info("profile %s locked; stopping cycle after %d turns", profile_id, stats.turns)
            break
        batch_deferred = False
        try:
            try:
                async with conn.transaction():
                    await set_tenant(conn, profile_id)
                    batch_written = 0
                    for rec in records:
                        action = await reconcile_record(conn, llm, embedder, profile_id, rec)
                        if action == "deferred":
                            stats.actions["deferred"] += 1
                            stats.errors += 1
                            raise _BatchDeferred()
                        stats.actions[action] += 1
                        if action in ("stored", "updated", "merged"):
                            batch_written += 1
                    last_turn = max(batch, key=lambda t: (t.created_at, uuid.UUID(t.assistant_msg_id)))
                    await conn.execute(
                        """
                        UPDATE consolidation_state SET
                            last_message_created_at = $1,
                            last_message_id = $2,
                            records_since_topic_update = records_since_topic_update + $3,
                            records_since_profile_update = records_since_profile_update + $3,
                            updated_at = NOW()
                        WHERE profile_id = $4
                        """,
                        last_turn.created_at,
                        uuid.UUID(last_turn.assistant_msg_id),
                        batch_written,
                        profile_id,
                    )
            except _BatchDeferred:
                batch_deferred = True
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", lock_key)

        if batch_deferred:
            break

        stats.turns += len(batch)
        stats.extracted += len(records)
        recent = (recent + [r["text"] for r in records])[-RECENT_RECORDS_FOR_CONTEXT:]

    got_lock = await conn.fetchval("SELECT pg_try_advisory_lock($1)", lock_key)
    if got_lock:
        try:
            await set_tenant(conn, profile_id)
            await _maybe_update_upper_layers(conn, llm, profile_id)
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", lock_key)

    return {"turns": stats.turns, "extracted": stats.extracted, **stats.actions, "errors": stats.errors}


async def run_cycle(dsn: str, llm, embedder, only_profile: str | None = None) -> None:
    """One worker cycle over all profiles (or one, when only_profile given).
    
    Connects fresh, registers the pgvector codec, enumerates profiles via
    the SECURITY DEFINER list_profile_ids() (C2: sage_app cannot read the
    profiles table), and logs a stats dict per profile.
    """
    conn = await asyncpg.connect(dsn)
    await register_vector(conn)
    try:
        if only_profile:
            profile_ids = [only_profile]
        else:
            profile_ids = [str(r["list_profile_ids"]) for r in await conn.fetch("SELECT list_profile_ids()")]
        for pid in profile_ids:
            result = await consolidate_profile_once(conn, pid, llm, embedder)
            logger.info("profile %s: %s", pid, result)
    finally:
        await conn.close()


def main() -> None:
    """CLI entry: --once for cron/systemd-timer runs, --profile to debug a
    single tenant; otherwise loops every SAGE_CONSOLIDATE_INTERVAL seconds.
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="SAGE consolidation worker")
    parser.add_argument("--once", action="store_true", help="run one cycle and exit")
    parser.add_argument("--profile", default=None, help="limit to one profile uuid")
    args = parser.parse_args()

    dsn = os.environ.get("SAGE_DSN")
    if not dsn:
        raise SystemExit("SAGE_DSN required")
    interval = int(os.environ.get("SAGE_CONSOLIDATE_INTERVAL", "300"))

    embedder = EmbeddingGenerator()

    async def loop() -> None:
        """Run cycles until --once or a non-positive interval stops us."""
        while True:
            await run_cycle(dsn, chat_json, embedder, args.profile)
            if args.once or interval <= 0:
                break
            await asyncio.sleep(interval)

    asyncio.run(loop())


if __name__ == "__main__":
    main()
