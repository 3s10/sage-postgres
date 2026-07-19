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
    user_msg_id: str
    assistant_msg_id: str
    user_text: str
    assistant_text: str
    created_at: datetime


@dataclass
class CycleStats:
    turns: int = 0
    extracted: int = 0
    actions: dict = field(default_factory=lambda: {"stored": 0, "skipped": 0, "updated": 0, "merged": 0})
    errors: int = 0


async def _load_checkpoint(conn: asyncpg.Connection, profile_id: str) -> datetime:
    await conn.execute(
        "INSERT INTO consolidation_state (profile_id) VALUES ($1) ON CONFLICT DO NOTHING",
        profile_id,
    )
    return await conn.fetchval(
        "SELECT last_message_created_at FROM consolidation_state WHERE profile_id = $1",
        profile_id,
    )


async def _fetch_new_turns(conn: asyncpg.Connection, profile_id: str, since: datetime) -> list[Turn]:
    """Pair consecutive user->assistant messages per conversation.

    Unpaired trailing user messages are deferred (the reply may not be written
    yet), as is anything younger than MIN_TURN_AGE_S."""
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=MIN_TURN_AGE_S)
    rows = await conn.fetch(
        """
        SELECT m.id, m.conversation_id, m.role, m.content, m.created_at
        FROM messages m
        WHERE m.profile_id = $1 AND m.created_at > $2 AND m.created_at < $3
          AND m.role IN ('user', 'assistant') AND m.content IS NOT NULL
        ORDER BY m.conversation_id, m.created_at
        LIMIT $4
        """,
        profile_id, since, cutoff, TURN_BATCH_SIZE * MAX_BATCHES_PER_CYCLE * 2,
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
    rows = await conn.fetch(
        """
        SELECT f.id, f.text, f.source_message_ids, fe.embedding <=> $1 AS distance
        FROM facts f
        JOIN fact_embeddings_384 fe ON f.id = fe.fact_id
        WHERE f.profile_id = $2 AND f.status = 'active' AND f.fact_type = $3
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
        logger.warning("reconcile LLM failed (%s); defaulting to store", exc)
        verdict = {"action": "store"}

    action = verdict.get("action") if isinstance(verdict, dict) else None
    target = next((c for c in candidates if c["id"] == str(verdict.get("target_id", ""))), None) \
        if isinstance(verdict, dict) else None

    # The LLM proposes; the code disposes. Anything malformed becomes `store`.
    if action == "skip" and target:
        return "skipped"
    if action == "update" and target:
        new_id = await _store_record(conn, profile_id, record["text"], record["type"],
                                     record["source_message_ids"], embedding)
        if new_id != target["id"]:
            await _supersede(conn, profile_id, target["id"], new_id)
        return "updated"
    if action == "merge" and target:
        merged_text = (verdict.get("merged_text") or "").strip()
        if merged_text and len(merged_text) <= MAX_RECORD_CHARS:
            merged_src = sorted(set(record["source_message_ids"]) | set(target["source_message_ids"]))
            new_id = await _store_record(conn, profile_id, merged_text, record["type"],
                                         merged_src, embedder.generate(merged_text))
            if new_id != target["id"]:
                await _supersede(conn, profile_id, target["id"], new_id)
            return "merged"
    if action not in (None, "store"):
        logger.warning("malformed reconcile verdict %r; storing", action)
    await _store_record(conn, profile_id, record["text"], record["type"],
                        record["source_message_ids"], embedding)
    return "stored"


async def consolidate_profile_once(conn, profile_id: str, llm, embedder) -> dict:
    """One cycle for one profile. One transaction per turn batch: extract ->
    reconcile -> advance checkpoint -> bump Phase 3 counters -> commit."""
    stats = CycleStats()

    got_lock = await conn.fetchval("SELECT pg_try_advisory_lock($1)", _profile_lock_key(profile_id))
    if not got_lock:
        return {"skipped": "locked"}
    try:
        await set_tenant(conn, profile_id)
        # set_tenant uses a transaction-local GUC; outside a transaction it
        # evaporates, so every statement below runs inside explicit
        # transactions with the tenant re-set.
        async with conn.transaction():
            await set_tenant(conn, profile_id)
            since = await _load_checkpoint(conn, profile_id)
            turns = await _fetch_new_turns(conn, profile_id, since)
            recent = await _recent_records(conn, profile_id)

        for i in range(0, min(len(turns), TURN_BATCH_SIZE * MAX_BATCHES_PER_CYCLE), TURN_BATCH_SIZE):
            batch = turns[i:i + TURN_BATCH_SIZE]
            try:
                records = extract_records(llm, batch, recent)
            except LlmError as exc:
                logger.warning("extraction failed, batch deferred: %s", exc)
                stats.errors += 1
                break  # do not advance the checkpoint past this batch
            async with conn.transaction():
                await set_tenant(conn, profile_id)
                for rec in records:
                    action = await reconcile_record(conn, llm, embedder, profile_id, rec)
                    stats.actions[action] += 1
                new_facts = stats.actions["stored"] + stats.actions["updated"] + stats.actions["merged"]
                await conn.execute(
                    """
                    UPDATE consolidation_state SET
                        last_message_created_at = $1,
                        records_since_topic_update = records_since_topic_update + $2,
                        records_since_profile_update = records_since_profile_update + $2,
                        updated_at = NOW()
                    WHERE profile_id = $3
                    """,
                    max(t.created_at for t in batch), len(records), profile_id,
                )
            stats.turns += len(batch)
            stats.extracted += len(records)
            recent = (recent + [r["text"] for r in records])[-RECENT_RECORDS_FOR_CONTEXT:]
    finally:
        await conn.execute("SELECT pg_advisory_unlock($1)", _profile_lock_key(profile_id))

    return {"turns": stats.turns, "extracted": stats.extracted, **stats.actions, "errors": stats.errors}


async def run_cycle(dsn: str, llm, embedder, only_profile: str | None = None) -> None:
    conn = await asyncpg.connect(dsn)
    await register_vector(conn)
    try:
        if only_profile:
            profile_ids = [only_profile]
        else:
            rows = await conn.fetch("SELECT id FROM profiles")
            profile_ids = [str(r["id"]) for r in rows]
        for pid in profile_ids:
            result = await consolidate_profile_once(conn, pid, llm, embedder)
            logger.info("profile %s: %s", pid, result)
    finally:
        await conn.close()


def main() -> None:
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
        while True:
            await run_cycle(dsn, chat_json, embedder, args.profile)
            if args.once or interval <= 0:
                break
            await asyncio.sleep(interval)

    asyncio.run(loop())


if __name__ == "__main__":
    main()
