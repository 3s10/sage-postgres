#!/bin/bash
# =====================================================
# deploy_schema.sh
# Deploy SAGE v2.0 PostgreSQL schema in order
# PRD v1.3: Run as sage_schema_owner on PostgreSQL host
# Usage: sudo -u postgres psql -d sage_memory -f deploy_schema.sh
#        (or copy each file and run as schema owner)
# =====================================================

set -euo pipefail

DB_NAME="${DB_NAME:-sage_memory}"
SCHEMA_DIR="$(dirname "$0")"

echo "=== SAGE Schema Deployment ==="
echo "Database: $DB_NAME"
echo ""

# Required: database must exist
psql -d "$DB_NAME" -tc "SELECT 1" > /dev/null 2>&1 || {
    echo "ERROR: Database $DB_NAME does not exist. Create it first:"
    echo "  createdb -O sage_schema_owner $DB_NAME"
    exit 1
}

# Run files in order
FILES=(
    01_profiles.sql
    02_graph.sql
    03_semantic.sql
    04_episodic.sql
    05_feedback.sql
    06_rls_policies.sql
    07_roles.sql
    08_functions.sql
)

for file in "${FILES[@]}"; do
    filepath="$SCHEMA_DIR/$file"
    if [[ ! -f "$filepath" ]]; then
        echo "ERROR: Missing $filepath"
        exit 1
    fi
    echo "Deploying $file..."
    psql -d "$DB_NAME" -f "$filepath"
    echo "  ✓ OK"
    echo ""
done

echo "=== Schema deployment complete ==="
echo ""
echo "Next steps:"
echo "1. Seed default profile with hashed API key"
echo "2. Run validation: psql -d $DB_NAME -f verify_rls.sql"
echo "3. Deploy FastAPI MCP server"
