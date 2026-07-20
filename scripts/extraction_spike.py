#!/usr/bin/env python3
"""Phase 0 Task 0.5 — extraction quality spike (gates Phase 2b worker rollout).

Run ON the SAGE host (needs SAGE_DSN + SAGE_LLM_URL + SAGE_LLM_MODEL):

  PYTHONPATH=src .venv/bin/python scripts/extraction_spike.py \
      --profile <uuid> [--turns 50] [--out spike_results.json]

Pulls recent turns (episodic messages if present, else reconstructed from
legacy agent_memory blobs), runs the worker's real EXTRACTION_SYSTEM prompt
through the local LLM in TURN_BATCH_SIZE batches, and writes every extracted
record to a JSON file with an empty "score" field per record.

A human then scores each record 1-5 (correct type? not over-generalized?
provenance plausible?). PASS gate: >= 85% of records score >= 4.
Record the outcome in docs/napmem/baseline.md.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import asyncpg
from pgvector.asyncpg import register_vector

from sage_consolidate import (
    TURN_BATCH_SIZE,
    Turn,
    _fetch_new_turns,
    extract_records,
)
from sage_db import set_tenant
from sage_llm import chat_json


async def _legacy_turns(conn, profile_id: str, limit: int) -> list[Turn]:
    """Reconstruct pseudo-turns from agent_memory blobs when the episodic
    store has no live messages yet (pre-Phase-2a capture)."""
    rows = await conn.fetch(
        "SELECT id, text, created_at FROM facts "
        "WHERE profile_id = $1 AND fact_type = 'agent_memory' "
        "ORDER BY created_at DESC LIMIT $2",
        profile_id, limit,
    )
    turns = []
    for r in rows:
        text = r["text"]
        if "\nAssistant: " not in text:
            continue
        user_part, asst_part = text.split("\nAssistant: ", 1)
        turns.append(Turn(
            user_msg_id=f"blob-{r['id']}",
            assistant_msg_id=f"blob-{r['id']}",
            user_text=user_part.removeprefix("User: "),
            assistant_text=asst_part,
            created_at=r["created_at"],
        ))
    turns.reverse()
    return turns


async def run(profile_id: str, n_turns: int, out_path: Path) -> None:
    """Pull turns (episodic first, legacy blobs as fallback), run the real
    extraction prompt in worker-sized batches, write records with empty
    score fields for human 1-5 grading.
    """
    conn = await asyncpg.connect(os.environ["SAGE_DSN"])
    await register_vector(conn)
    try:
        async with conn.transaction():
            await set_tenant(conn, profile_id)
            epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
            turns = await _fetch_new_turns(conn, profile_id, epoch)
            source = "episodic"
            if not turns:
                turns = await _legacy_turns(conn, profile_id, n_turns)
                source = "legacy_blobs"
        turns = turns[-n_turns:]
        print(f"{len(turns)} turns from {source}")

        all_records = []
        for i in range(0, len(turns), TURN_BATCH_SIZE):
            batch = turns[i:i + TURN_BATCH_SIZE]
            try:
                records = extract_records(chat_json, batch, [r["text"] for r in all_records[-10:]])
            except Exception as exc:
                print(f"batch {i // TURN_BATCH_SIZE}: LLM error: {exc}")
                continue
            for rec in records:
                rec["score"] = None  # human fills 1-5
                rec["notes"] = ""
            all_records.extend(records)
            print(f"batch {i // TURN_BATCH_SIZE}: {len(records)} records")

        out_path.write_text(json.dumps({
            "profile_id": profile_id,
            "turn_source": source,
            "turns_processed": len(turns),
            "gate": "PASS requires >=85% of records scored >=4 by a human",
            "records": all_records,
        }, indent=2), encoding="utf-8")
        print(f"\nwrote {out_path} — score each record 1-5, then compute the gate.")
    finally:
        await conn.close()


def main() -> None:
    """CLI wrapper: --profile (required), --turns, --out."""
    p = argparse.ArgumentParser(description="NapMem extraction quality spike")
    p.add_argument("--profile", required=True, help="profile uuid")
    p.add_argument("--turns", type=int, default=50)
    p.add_argument("--out", type=Path, default=Path("spike_results.json"))
    args = p.parse_args()
    asyncio.run(run(args.profile, args.turns, args.out))


if __name__ == "__main__":
    main()
