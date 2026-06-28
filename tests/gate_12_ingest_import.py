#!/usr/bin/env python3
"""Gate 12: Hermes ingest module imports and sqlite helpers work."""
from __future__ import annotations

import os
import sqlite3
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from helpers import gate_skip


def main() -> int:
    print("[Gate 12] Ingest Import Smoke Test")
    try:
        import hermes_ingest  # noqa: F401
        from hermes_ingest import sqlite_dict, row_get
    except ImportError as exc:
        if gate_skip(f"hermes_ingest import failed ({exc})"):
            return 1
        return 0

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE t (id INTEGER, role TEXT)")
    conn.execute("INSERT INTO t VALUES (1, 'user')")
    row = conn.execute("SELECT * FROM t").fetchone()
    assert sqlite_dict(row)["role"] == "user"
    assert row_get(row, "missing", "default") == "default"
    conn.close()
    print("  PASS: sqlite_dict / row_get")
    print("[Gate 12] PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
