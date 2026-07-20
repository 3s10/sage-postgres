"""Benchmark idempotent ingestion."""
import asyncio
import os
import sqlite3
import sys
import time
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import asyncpg

DSN = os.environ.get("SAGE_DSN", "postgresql://sage_app@localhost/sage")


def build_db(path: str, sessions: int, messages_per_session: int) -> None:
    """Synthesize a small Hermes-shaped SQLite DB (sessions + messages)."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE sessions (id TEXT, started_at REAL, title TEXT, source TEXT)")
    conn.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, tool_call_id TEXT, created_at REAL)")
    base = 1700000000.0
    for s in range(sessions):
        sid = f"sess-{s}"
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (sid, base + s, f"title {s}", "cli"))
        for m in range(messages_per_session):
            conn.execute(
                "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
                (sid, "user" if m % 2 == 0 else "assistant", f"msg {m}", base + s + m / 100),
            )
    conn.commit()
    conn.close()


async def main() -> None:
    """Time first ingest vs idempotent re-ingest of the synthetic DB."""
    from hermes_ingest import ingest_sessions

    db_path = "/tmp/bench_ingest.db"
    Path(db_path).unlink(missing_ok=True)
    build_db(db_path, sessions=10, messages_per_session=50)
    profile_id = str(uuid.uuid4())

    conn = await asyncpg.connect(DSN)
    t0 = time.perf_counter()
    await ingest_sessions(db_path, profile_id, conn)
    first_ms = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    await ingest_sessions(db_path, profile_id, conn)
    second_ms = (time.perf_counter() - t0) * 1000
    await conn.close()

    print(f"ingest_first_ms={first_ms:.1f}")
    print(f"ingest_second_ms={second_ms:.1f}")
    assert second_ms < first_ms, "re-ingest should be faster due to idempotency"


if __name__ == "__main__":
    from pathlib import Path
    asyncio.run(main())
