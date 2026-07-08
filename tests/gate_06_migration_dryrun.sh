#!/bin/bash
# Gate 06: Migration dry-run
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=gate_common.sh
source "$SCRIPT_DIR/gate_common.sh"

echo "[Gate 06] Migration Dry-Run Test"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
python3 "$REPO_ROOT/tests/fixtures/build_ci_sage_fixture.py"
SAGE_DIR="${SAGE_DIR:-$REPO_ROOT/tests/fixtures/ci_sage}"
PROFILE="${SAGE_TEST_PROFILE:-00000000-0000-4000-8000-c10000000001}"
MIGRATE_DSN="${SAGE_MIGRATE_DSN:-${SAGE_DSN:-postgresql://sage_migrator@localhost/sage}}"

if [ ! -d "$SAGE_DIR" ]; then
    gate_skip "SAGE directory not found: $SAGE_DIR"
fi

PYTHON="${SAGE_VENV_PYTHON:-/home/tristen/sage-postgres/.venv/bin/python}"
PYTHONPATH="$REPO_ROOT/src" "$PYTHON" "$REPO_ROOT/src/sage_migrate.py" \
    --dry-run \
    --sage-dir "$SAGE_DIR" \
    --profile "$PROFILE" \
    --dsn "$MIGRATE_DSN"
echo "  PASS: Dry-run completed"
