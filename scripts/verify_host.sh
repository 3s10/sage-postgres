#!/bin/bash
# verify_host.sh — confirm SAGE host version, config, and (optionally) full test suite
#
# Usage:
#   bash scripts/verify_host.sh              # fast: version + config + smoke
#   bash scripts/verify_host.sh --full       # + gates + pytest + tenant lint
#
# Expects repo at $SAGE_REPO (default ~/sage-postgres) with .env present.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SAGE_REPO="${SAGE_REPO:-$REPO_ROOT}"
HERMES_DIR="${HERMES_DIR:-$HOME/.hermes}"
FULL=0
FAIL=0

for arg in "$@"; do
    case "$arg" in
        --full) FULL=1 ;;
        -h|--help)
            echo "Usage: bash scripts/verify_host.sh [--full]"
            exit 0
            ;;
        *) echo "Unknown arg: $arg" >&2; exit 2 ;;
    esac
done

warn() { echo "  WARN: $*"; }
fail() { echo "  FAIL: $*"; FAIL=1; }
pass() { echo "  OK: $*"; }

section() { echo; echo "=== $1 ==="; }

section "1. Git version"
cd "$SAGE_REPO"
BRANCH="$(git branch --show-current)"
HEAD="$(git rev-parse --short HEAD)"
pass "repo=$SAGE_REPO branch=$BRANCH commit=$HEAD"

if [ "$BRANCH" != "main" ]; then
    warn "not on main (expected after PR #7 merge); run: git checkout main && git pull"
fi

if ! git merge-base --is-ancestor 2cc89b8 HEAD 2>/dev/null; then
    warn "commit $HEAD is older than PR #7 merge (2cc89b8); run: git pull origin main"
fi

if [ -f docs/MERGE_NOTE_PR7.md ]; then
    pass "docs/MERGE_NOTE_PR7.md present"
else
    warn "missing docs/MERGE_NOTE_PR7.md — pull latest main"
fi

section "2. Environment (.env)"
ENV_FILE="$SAGE_REPO/.env"
if [ ! -f "$ENV_FILE" ]; then
    fail "missing $ENV_FILE"
else
    pass ".env exists"
    PERMS="$(stat -c '%a' "$ENV_FILE" 2>/dev/null || stat -f '%OLp' "$ENV_FILE")"
    [ "$PERMS" = "600" ] && pass ".env mode 600" || warn ".env should be chmod 600 (is $PERMS)"

    set -a
    # shellcheck source=/dev/null
    source "$ENV_FILE"
    set +a

    for key in SAGE_DSN SAGE_SCHEMA_DSN SAGE_HOST SAGE_PORT SAGE_WORKERS SAGE_PII_POLICY; do
        if [ -z "${!key:-}" ]; then
            fail "$key not set in .env"
        else
            pass "$key set"
        fi
    done

    if [ "${SAGE_HOST:-}" != "127.0.0.1" ]; then
        fail "SAGE_HOST=${SAGE_HOST:-unset} — must be 127.0.0.1 (loopback only)"
    else
        pass "SAGE_HOST=127.0.0.1"
    fi

    if [ "${SAGE_WORKERS:-1}" != "1" ]; then
        fail "SAGE_WORKERS=${SAGE_WORKERS} — only 1 is supported"
    fi

    if [ "${SAGE_PII_POLICY:-reject}" != "reject" ]; then
        warn "SAGE_PII_POLICY=${SAGE_PII_POLICY:-unset} (production should be reject)"
    fi

    if [ -z "${SAGE_AUTH_FAILURE_LIMIT:-}" ]; then
        warn "SAGE_AUTH_FAILURE_LIMIT not set (recommend 50)"
    else
        pass "SAGE_AUTH_FAILURE_LIMIT=${SAGE_AUTH_FAILURE_LIMIT}"
    fi
fi

section "3. API process & network"
if curl -sf --max-time 3 http://127.0.0.1:8744/health >/dev/null 2>&1; then
    HEALTH="$(curl -sf http://127.0.0.1:8744/health)"
    pass "health: $HEALTH"
else
    fail "http://127.0.0.1:8744/health unreachable — is sage-mcp running?"
fi

if curl -sf --max-time 3 http://127.0.0.1:8744/ready >/dev/null 2>&1; then
    pass "ready probe OK"
else
    fail "http://127.0.0.1:8744/ready failed"
fi

if command -v ss >/dev/null; then
    if ss -tlnp 2>/dev/null | grep -q '0.0.0.0:8744'; then
        fail "port 8744 bound to 0.0.0.0 — must be 127.0.0.1 only"
    elif ss -tlnp 2>/dev/null | grep -q '127.0.0.1:8744'; then
        pass "8744 bound to 127.0.0.1 only"
    else
        warn "could not confirm 127.0.0.1:8744 bind (ss output unclear)"
    fi
fi

if command -v pg_isready >/dev/null; then
    pg_isready -h localhost -p 5432 >/dev/null && pass "PostgreSQL accepting connections" || fail "PostgreSQL not ready"
fi

# uvicorn is not --reload: git pull updates disk but not the in-memory process.
if command -v systemctl >/dev/null; then
    if systemctl --user is-active --quiet sage-mcp.service 2>/dev/null; then
        SRC_COMMIT_EPOCH="$(git log -1 --format=%ct -- src/ 2>/dev/null || echo 0)"
        SVC_START_STR="$(systemctl --user show sage-mcp.service -p ActiveEnterTimestamp --value 2>/dev/null || true)"
        if [ -n "$SVC_START_STR" ] && [ "${SRC_COMMIT_EPOCH:-0}" -gt 0 ]; then
            SVC_EPOCH="$(date -d "$SVC_START_STR" +%s 2>/dev/null || true)"
            if [ -n "$SVC_EPOCH" ] && [ "$SVC_EPOCH" -lt "$SRC_COMMIT_EPOCH" ]; then
                fail "sage-mcp started before latest src/ commit — stale code in memory; run: systemctl --user restart sage-mcp.service"
            else
                pass "sage-mcp process started after latest src/ commit"
            fi
        else
            warn "could not compare sage-mcp start time to src/ commit (missing timestamp)"
        fi
    elif systemctl is-active --quiet sage-mcp.service 2>/dev/null; then
        warn "sage-mcp runs as system unit — compare start time manually after git pull"
    else
        warn "sage-mcp.service not active under systemctl --user (health curl may still pass via another supervisor)"
    fi
fi

section "4. Hermes connector"
if [ -x "$HERMES_DIR/bin/sage-memory" ]; then
    pass "sage-memory CLI installed"
    if [ -f "$HERMES_DIR/sage.env" ]; then
        pass "sage.env present"
        if "$HERMES_DIR/bin/sage-memory" health >/dev/null 2>&1; then
            pass "sage-memory health OK"
        else
            fail "sage-memory health failed — check SAGE_BASE_URL / SAGE_API_KEY in sage.env"
        fi
    else
        warn "missing $HERMES_DIR/sage.env"
    fi
else
    warn "sage-memory not found — run: bash client/hermes/install_connector.sh"
fi

if [ -f "$HERMES_DIR/plugins/sage-postgres/__init__.py" ]; then
    pass "MemoryProvider plugin installed"
else
    warn "MemoryProvider plugin missing — re-run install_connector.sh"
fi

section "5. Quick pytest (offline)"
if [ -x "$SAGE_REPO/.venv/bin/pytest" ]; then
    # ponytail: CI never sets SAGE_ENV; production import guards break TestClient fixtures
    env -u SAGE_ENV PYTHONPATH="$SAGE_REPO/src" "$SAGE_REPO/.venv/bin/pytest" \
        "$SAGE_REPO/tests/test_pii_guard.py" \
        "$SAGE_REPO/tests/test_guard.py" \
        "$SAGE_REPO/tests/test_sage_auth.py" \
        "$SAGE_REPO/tests/test_module_reload.py" \
        -q --tb=line >/dev/null && pass "offline pytest OK" || fail "offline pytest failed"
else
    warn "no .venv/bin/pytest — skip offline pytest"
fi

if [ "$FULL" -eq 1 ]; then
    if [ ! -f "$ENV_FILE" ]; then
        fail "cannot run --full without .env"
    else
    section "6. Full gates (--require-live)"
    export SAGE_TEST_DSN="${SAGE_TEST_DSN:-$SAGE_DSN}"
    set -a
    source "$ENV_FILE"
    set +a
    if "$SAGE_REPO/.venv/bin/python" "$SAGE_REPO/tests/run_all_gates.py" --require-live; then
        pass "all 12 gates PASS"
    else
        fail "one or more gates failed"
    fi

    section "7. CI pytest suite (live DB)"
    env -u SAGE_ENV PYTHONPATH="$SAGE_REPO/src" "$SAGE_REPO/.venv/bin/pytest" \
        "$SAGE_REPO/tests/test_guard.py" \
        "$SAGE_REPO/tests/test_pii_guard.py" \
        "$SAGE_REPO/tests/test_migrate_hotfix.py" \
        "$SAGE_REPO/tests/test_server_security.py" \
        "$SAGE_REPO/tests/test_tenant_http_isolation.py" \
        "$SAGE_REPO/tests/test_message_sequence.py" \
        -v --tb=short || fail "live pytest suite failed"

    section "8. Tenant boundary lint"
    "$SAGE_REPO/.venv/bin/python" "$SAGE_REPO/scripts/lint_tenant_boundary.py" && pass "tenant lint OK" || fail "tenant lint failed"
    fi
fi

section "Summary"
if [ "$FAIL" -eq 0 ]; then
    echo "HOST VERIFICATION PASSED"
    if [ "$FULL" -eq 0 ]; then
        echo "Tip: run with --full for gates + live pytest + lint"
    fi
    exit 0
else
    echo "HOST VERIFICATION FAILED — fix items above"
    exit 1
fi
