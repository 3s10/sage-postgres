#!/bin/bash
# Gate 00: Schema deploy + verify (requires local PostgreSQL + superuser DSN)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=gate_common.sh
source "$SCRIPT_DIR/gate_common.sh"

SCHEMA_DSN="${SAGE_SCHEMA_DSN:-postgresql://postgres@localhost/sage_test}"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

echo "[Gate 00] DDL deploy + verify"
echo "  DSN: $SCHEMA_DSN"

if ! command -v psql >/dev/null 2>&1; then
    gate_skip "psql not installed"
fi

if ! psql "$SCHEMA_DSN" -c "SELECT 1" >/dev/null 2>&1; then
    gate_skip "cannot connect to $SCHEMA_DSN"
fi

bash "$REPO_ROOT/schema/deploy_schema.sh" "$SCHEMA_DSN"
echo "  PASS: schema deployed and verified"
