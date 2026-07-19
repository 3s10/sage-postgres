#!/bin/bash
# deploy_sage_host.sh — standard deploy for the SAGE host (tristen-MS-7A74).
# Run ON the host as the sage user:  bash scripts/deploy_sage_host.sh
#
# Order matters: schema BEFORE restart — new server code references columns
# added by migrations (e.g. facts.status from 10_records.sql).
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== git pull =="
git pull --ff-only
git log --oneline -1

echo "== apply NapMem migrations (idempotent) =="
# Base schema (00-08) is managed by schema/deploy_schema.sh on fresh installs;
# only the NapMem additions are (re)applied here. 07_roles is deliberately
# excluded — CREATE ROLE is not idempotent.
source .env
for f in schema/09_fts.sql schema/10_records.sql schema/11_tracks.sql schema/12_worker_helpers.sql schema/13_checkpoint_message_id.sql; do
    echo "-- $f"
    psql "$SAGE_SCHEMA_DSN" -v ON_ERROR_STOP=1 -q -f "$f"
done

echo "== restart service =="
systemctl --user restart sage-mcp.service
sleep 2
systemctl --user is-active sage-mcp.service
curl -sf http://127.0.0.1:8744/health
echo

echo "== deploy complete =="
