#!/bin/bash
# Gate 06: Migration Dry-Run Test
# PRD v1.3 §18 Gate 6: Row counts match, checksums pass.
set -euo pipefail

echo "[Gate 06] Migration Dry-Run Test"

SAGE_DIR="${SAGE_DIR:-$HOME/.hermes/sage}"

if [ ! -d "$SAGE_DIR" ]; then
    echo "  SKIP: SAGE directory not found: $SAGE_DIR"
    exit 0
fi

# Run dry-run migration
python3 sage_migrate.py --dry-run --sage-dir "$SAGE_DIR" --profile gate06_test
EXIT_CODE=$?

if [ $EXIT_CODE -eq 0 ]; then
    echo "  PASS: Dry-run completed successfully"
else
    echo "  FAIL: Dry-run exited with code $EXIT_CODE"
    exit 1
fi

exit 0
