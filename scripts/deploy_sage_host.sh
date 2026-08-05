#!/bin/bash
# deploy_sage_host.sh — standard deploy for the SAGE host (<SAGE-HOST>).
# Run ON the host as the sage user:  bash scripts/deploy_sage_host.sh
#
# Order matters: schema BEFORE restart — new server code references columns
# added by migrations (e.g. facts.status from 10_records.sql).
#
# Everything lives inside main() so bash parses the ENTIRE script before
# executing any of it. Without this, `git pull` updating this very file
# mid-run makes bash execute a half-stale script (bit us 2026-07-19: the
# pull added migrations 12/13 to the list below, but the in-flight run
# iterated the pre-pull list and skipped them).
set -euo pipefail

main() {
    cd "$(dirname "$0")/.."

    echo "== git pull =="
    git pull --ff-only
    git log --oneline -1

    echo "== NOTE =="
    echo "If the pull above updated scripts/deploy_sage_host.sh itself, re-run"
    echo "this script once so the new version (e.g. new migrations) executes."

    echo "== apply NapMem migrations (idempotent) =="
    # Base schema (00-08) is managed by schema/deploy_schema.sh on fresh
    # installs; only the NapMem additions are (re)applied here. 07_roles is
    # deliberately excluded — CREATE ROLE is not idempotent.
    source .env
    for f in schema/09_fts.sql schema/10_records.sql schema/11_tracks.sql \
             schema/12_worker_helpers.sql schema/13_checkpoint_message_id.sql \
             schema/14_napmem_grants.sql schema/15_profile_id_grant.sql \
             schema/16_rate_limit.sql schema/17_active_retrieval.sql; do
        echo "-- $f"
        psql "$SAGE_SCHEMA_DSN" -v ON_ERROR_STOP=1 -q -f "$f"
    done

    echo "== restart service =="
    systemctl --user restart sage-mcp.service
    sleep 2
    systemctl --user is-active sage-mcp.service
    curl -sf http://127.0.0.1:8744/health
    echo

    echo "== R3 deploy verification =="
    bash scripts/verify_r3_deploy.sh

    echo "== deploy complete =="
}

main "$@"
