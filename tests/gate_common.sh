#!/bin/bash
# Shared helpers for bash validation gates.
gate_skip() {
    echo "  SKIP: $1"
    if [ "${SAGE_GATES_REQUIRE_LIVE:-}" = "1" ] || [ "${SAGE_GATES_REQUIRE_LIVE:-}" = "true" ]; then
        echo "  FAIL: SAGE_GATES_REQUIRE_LIVE set and gate skipped"
        exit 1
    fi
    exit 0
}
