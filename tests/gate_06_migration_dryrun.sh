#!/bin/bash
# Gate 06: Migration dry-run
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=gate_common.sh
source "$SCRIPT_DIR/gate_common.sh"

echo "[Gate 06] Migration Dry-Run Test"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
SAGE_DIR="${SAGE_DIR:-$HOME/.hermes/sage}"
PROFILE="${SAGE_TEST_PROFILE:-00000000-0000-4000-8000-000000000001}"

if [ ! -d "$SAGE_DIR" ]; then
    gate_skip "SAGE directory not found: $SAGE_DIR"
fi

PYTHONPATH="$REPO_ROOT/src" python3 "$REPO_ROOT/src/sage_migrate.py" \
    --dry-run \
    --sage-dir "$SAGE_DIR" \
    --profile "$PROFILE"
echo "  PASS: Dry-run completed"
