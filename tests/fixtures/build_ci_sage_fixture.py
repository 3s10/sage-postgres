#!/usr/bin/env python3
"""Build minimal SQLite files for gate 06 migration dry-run."""
from __future__ import annotations

import sqlite3
from pathlib import Path

OUT = Path(__file__).parent / "ci_sage"


def _db(name: str) -> sqlite3.Connection:
    path = OUT / name
    path.unlink(missing_ok=True)  # rebuild from scratch so re-runs don't collide
    conn = sqlite3.connect(path)
    return conn


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    g = _db("graph_store.db")
    g.execute("CREATE TABLE nodes (id TEXT PRIMARY KEY, node_type TEXT, label TEXT, properties TEXT, created_at TEXT, updated_at TEXT)")
    g.execute("INSERT INTO nodes VALUES ('n1', 'entity', 'node one', '{}', '2020-01-01', '2020-01-01')")
    g.execute("CREATE TABLE edges (id TEXT PRIMARY KEY, from_node_id TEXT, to_node_id TEXT, edge_type TEXT, weight REAL, properties TEXT, created_at TEXT)")
    g.execute("INSERT INTO edges VALUES ('e1', 'n1', 'n1', 'relates_to', 1.0, '{}', '2020-01-01')")
    g.commit()
    g.close()

    s = _db("semantic_store.db")
    s.execute("CREATE TABLE facts (id TEXT PRIMARY KEY, fact_type TEXT, text TEXT, source TEXT, confidence REAL, metadata TEXT, created_at TEXT)")
    s.execute("INSERT INTO facts VALUES ('f1', 'concept', 'ci fixture fact', 'fixture', 1.0, '{}', '2020-01-01')")
    s.commit()
    s.close()

    e = _db("episodic_store.db")
    e.execute("CREATE TABLE conversations (id TEXT PRIMARY KEY, hermes_session_id TEXT, title TEXT, source TEXT, started_at TEXT, metadata TEXT)")
    e.execute("INSERT INTO conversations VALUES ('c1', 'c1', 't', 'cli', '2020-01-01', '{}')")
    e.execute("CREATE TABLE messages (id TEXT PRIMARY KEY, conversation_id TEXT, sequence_number INTEGER, role TEXT, content TEXT, tool_call_id TEXT, tool_name TEXT, tool_calls TEXT, token_count INTEGER, reasoning TEXT, metadata TEXT, created_at TEXT)")
    e.execute("INSERT INTO messages VALUES ('m1', 'c1', 1, 'user', 'hello', NULL, NULL, '[]', NULL, NULL, '{}', '2020-01-01')")
    e.commit()
    e.close()

    f = _db("feedback.db")
    f.execute("CREATE TABLE feedback (id TEXT PRIMARY KEY, fact_id TEXT, conversation_id TEXT, message_id TEXT, query TEXT, expected_result TEXT, actual_result TEXT, rating INTEGER, notes TEXT, created_at TEXT)")
    f.execute("INSERT INTO feedback VALUES ('fb1', NULL, 'c1', 'm1', 'q', NULL, NULL, 5, NULL, '2020-01-01')")
    f.commit()
    f.close()

    print(f"  Built fixture SQLite stores in {OUT}")


if __name__ == "__main__":
    main()
