#!/bin/bash
# verify_r3_deploy.sh — post-deploy checks for Round 3 server invariants.
# Run ON the SAGE host after deploy_sage_host.sh (or standalone).
set -euo pipefail

cd "$(dirname "$0")/.."
source .env 2>/dev/null || true

BASE="${SAGE_VERIFY_URL:-http://127.0.0.1:${SAGE_PORT:-8744}}"
echo "== health =="
curl -sf "$BASE/health" | head -c 200
echo

echo "== ready =="
curl -sf "$BASE/ready" | head -c 200
echo

# Permission boundary checks must use the sage_app role DSN (SAGE_DSN), not
# the migrator/superuser DSN (SAGE_SCHEMA_DSN) — a superuser can read
# api_key_hash, which would make this check always FAIL. SAGE_SCHEMA_DSN is
# only used to confirm the table exists.
if [[ -n "${SAGE_SCHEMA_DSN:-}" ]]; then
    echo "== worker table grants (sage_app read, no api_key_hash) =="
    psql "$SAGE_SCHEMA_DSN" -v ON_ERROR_STOP=1 -q -c "SELECT 1 FROM consolidation_state LIMIT 1"
    if [[ -z "${SAGE_DSN:-}" ]]; then
        echo "WARN: SAGE_DSN not set — cannot verify api_key_hash denial (needs sage_app role DSN)" >&2
    else
        if psql "$SAGE_DSN" -c "SELECT api_key_hash FROM profiles LIMIT 0" 2>/dev/null; then
            echo "FAIL: sage_app can read api_key_hash" >&2
            exit 1
        fi
        echo "api_key_hash correctly denied (sage_app role)"
    fi
fi

if [[ -n "${SAGE_VERIFY_API_KEY:-}" ]]; then
    echo "== stats shape (R3-P5) =="
    stats=$(curl -sf -H "Authorization: Bearer $SAGE_VERIFY_API_KEY" "$BASE/api/v1/stats")
    echo "$stats" | grep -q profile_storage_breakdown || {
        echo "FAIL: stats missing profile_storage_breakdown" >&2
        exit 1
    }
    echo "stats OK"
else
    echo "== stats skipped (set SAGE_VERIFY_API_KEY in .env to enable) =="
fi

if [[ "${SAGE_ENV:-development}" == "production" ]]; then
    if [[ "${SAGE_VERIFY_STORE_EMBEDDINGS:-}" == "off" ]]; then
        echo "FAIL: SAGE_VERIFY_STORE_EMBEDDINGS=off in production (R8-S1)" >&2
        exit 1
    else
        echo "embedding verify: on (explicit or production default)"
    fi
    if [[ "${SAGE_PII_POLICY:-reject}" == "off" ]]; then
        echo "FAIL: SAGE_PII_POLICY=off in production (R8-S1)" >&2
        exit 1
    fi
fi

echo "== verify_r3_deploy complete =="
