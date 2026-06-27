#!/bin/bash
# deploy_schema.sh — Ordered PostgreSQL schema deployment
# Usage: bash deploy_schema.sh <DSN>
# Example: bash deploy_schema.sh "postgresql://sage_app:pass@localhost/sage"

set -euo pipefail

DSN="${1:-postgresql://sage_app@localhost/sage}"
SCHEMA_DIR="$(dirname "$0")"

FILES=(
    00_extensions.sql
    01_profiles.sql
    02_graph.sql
    03_semantic.sql
    04_episodic.sql
    05_feedback.sql
    06_migration_state.sql
    07_roles.sql
    02_pgaudit.sql    # Must run AFTER PostgreSQL restart with pgaudit in shared_preload_libraries
)

echo "=== SAGE Schema Deployment ==="
echo "Target: $DSN"
echo ""

for file in "${FILES[@]}"; do
    path="$SCHEMA_DIR/$file"
    if [[ ! -f "$path" ]]; then
        echo "ERROR: Missing $path"
        exit 1
    fi
    echo "[DEPLOY] $file"
    psql "$DSN" -f "$path" -v ON_ERROR_STOP=1
    echo "[OK] $file"
    echo ""
done

echo "=== Schema Deployment Complete ==="
echo "Run verification: psql \$DSN -f verify_schema.sql"
