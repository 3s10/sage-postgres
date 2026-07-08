"""Drop and recreate sage DB + roles for a clean deploy.

Connects over TCP with the superuser credentials from .env (SAGE_SCHEMA_DSN),
targeting the postgres maintenance DB so `sage` itself can be dropped.
No sudo / peer auth required.
"""
import os
import sys
from pathlib import Path

import psycopg2

ENV_FILE = Path(__file__).parent / ".env"


def schema_dsn() -> str:
    dsn = os.environ.get("SAGE_SCHEMA_DSN")
    if not dsn and ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            if line.startswith("SAGE_SCHEMA_DSN="):
                dsn = line.split("=", 1)[1].strip()
                break
    if not dsn:
        sys.exit("SAGE_SCHEMA_DSN not set and not found in .env")
    # Connect to the maintenance DB: cannot drop `sage` while connected to it
    return dsn.rsplit("/", 1)[0] + "/postgres"


def main() -> None:
    conn = psycopg2.connect(schema_dsn())
    conn.autocommit = True  # DROP/CREATE DATABASE cannot run in a transaction
    with conn.cursor() as cur:
        cur.execute("DROP DATABASE IF EXISTS sage;")
        cur.execute("CREATE DATABASE sage;")
        cur.execute("DROP ROLE IF EXISTS sage_app, sage_schema_owner, sage_migrator;")
    conn.close()
    print("clean slate ready")


if __name__ == "__main__":
    main()
