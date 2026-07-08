#!/bin/bash
# Gate 05: pgAudit End-to-End Test
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=gate_common.sh
source "$SCRIPT_DIR/gate_common.sh"

echo "[Gate 05] pgAudit End-to-End Test"

PGDB="${SAGE_SCHEMA_DSN:-${SAGE_DSN:-postgresql://postgres@localhost/sage}}"
if ! psql "$PGDB" -tc "SELECT extname FROM pg_extension WHERE extname = 'pgaudit';" 2>/dev/null | grep -q pgaudit; then
    gate_skip "pgAudit extension not installed"
fi

LOG_DEST=$(psql "$PGDB" -tc "SHOW log_destination;" | xargs)
if [ "$LOG_DEST" != "syslog" ]; then
    echo "  FAIL: log_destination='$LOG_DEST' (expected 'syslog')"
    exit 1
fi

TEST_TABLE="gate05_audit_$(date +%s)"
psql "$PGDB" -c "CREATE TABLE ${TEST_TABLE} (id INT);" > /dev/null
psql "$PGDB" -c "DROP TABLE ${TEST_TABLE};" > /dev/null
sleep 2

SYSLOG_FOUND=0
if [ -f /var/log/syslog ] && grep -q "AUDIT: SESSION" /var/log/syslog 2>/dev/null; then
    SYSLOG_FOUND=1
elif [ -f /var/log/messages ] && grep -q "AUDIT: SESSION" /var/log/messages 2>/dev/null; then
    SYSLOG_FOUND=1
fi

if [ "$SYSLOG_FOUND" -eq 1 ]; then
    echo "  PASS: pgAudit events found in syslog"
else
    echo "  FAIL: No pgAudit events in syslog"
    exit 1
fi
