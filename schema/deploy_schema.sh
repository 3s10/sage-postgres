#!/bin/bash
# deploy_schema.sh — Ordered PostgreSQL schema deployment
# Usage: bash deploy_schema.sh [DSN]
# Example: bash deploy_schema.sh "postgresql://postgres@localhost/sage"
#
# Requires a superuser or sage_schema_owner login. Do NOT use sage_app for DDL.

set -euo pipefail

DSN="${1:-postgresql://postgres@localhost/sage}"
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
    08_retention.sql
    09_fts.sql
    10_records.sql
    11_tracks.sql
    12_worker_helpers.sql
    13_checkpoint_message_id.sql
    14_napmem_grants.sql
    15_profile_id_grant.sql
    16_rate_limit.sql
    17_active_retrieval.sql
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

echo "[VERIFY] Running verify_schema.sql"
psql "$DSN" -f "$SCHEMA_DIR/verify_schema.sql" -v ON_ERROR_STOP=1

echo ""
echo "=== Schema Deployment Complete ==="
echo "pgAudit: after shared_preload_libraries='pgaudit' + restart, run:"
echo "  psql \"\$DSN\" -f $SCHEMA_DIR/02_pgaudit.sql"
