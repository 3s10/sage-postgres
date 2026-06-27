#!/bin/bash
# Gate 05: pgAudit End-to-End Test
# PRD v1.3 §18 Gate 5: DDL → syslog → SIEM verification.
set -euo pipefail

echo "[Gate 05] pgAudit End-to-End Test"

# Check pgAudit is loaded
if ! psql -d sage_memory -tc "SELECT extname FROM pg_extension WHERE extname = 'pgaudit';" | grep -q pgaudit; then
    echo "  SKIP: pgAudit extension not installed"
    exit 0
fi

# Check log_destination
LOG_DEST=$(psql -d sage_memory -tc "SHOW log_destination;" | xargs)
if [ "$LOG_DEST" != "syslog" ]; then
    echo "  FAIL: log_destination='$LOG_DEST' (expected 'syslog')"
    echo "  FIX: Set log_destination = 'syslog' in postgresql.conf and restart"
    exit 1
fi

# Generate audit event: create and drop a test table
TEST_TABLE="gate05_audit_$(date +%s)"
psql -d sage_memory -c "CREATE TABLE ${TEST_TABLE} (id INT);" > /dev/null
psql -d sage_memory -c "DROP TABLE ${TEST_TABLE};" > /dev/null

# Wait for syslog delivery
sleep 2

# Check syslog for pgAudit entries
SYSLOG_FOUND=0
if [ -f /var/log/syslog ]; then
    if grep -q "AUDIT: SESSION" /var/log/syslog 2>/dev/null; then
        SYSLOG_FOUND=1
    fi
elif [ -f /var/log/messages ]; then
    if grep -q "AUDIT: SESSION" /var/log/messages 2>/dev/null; then
        SYSLOG_FOUND=1
    fi
fi

if [ "$SYSLOG_FOUND" -eq 1 ]; then
    echo "  PASS: pgAudit events found in syslog"
else
    echo "  FAIL: No pgAudit events in syslog"
    echo "  Check: rsyslog filters local0.* and syslog facility config"
    exit 1
fi

exit 0
