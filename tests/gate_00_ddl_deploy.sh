#!/bin/bash
# Gate 00: Schema deploy + verify (requires local PostgreSQL + superuser DSN)
set -euo pipefail

SCHEMA_DSN="${SAGE_SCHEMA_DSN:-postgresql://postgres@localhost/sage_test}"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "[Gate 00] DDL deploy + verify"
echo "  DSN: $SCHEMA_DSN"

if ! command -v psql >/dev/null 2>&1; then
    echo "  SKIP: psql not installed"
    exit 0
fi

if ! psql "$SCHEMA_DSN" -c "SELECT 1" >/dev/null 2>&1; then
    echo "  SKIP: cannot connect to $SCHEMA_DSN"
    exit 0
fi

bash "$REPO_ROOT/schema/deploy_schema.sh" "$SCHEMA_DSN"
echo "  PASS: schema deployed and verified"
