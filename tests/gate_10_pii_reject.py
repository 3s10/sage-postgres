#!/usr/bin/env python3
"""Gate 10: PII guard rejects sensitive data on persist paths."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from helpers import BASE_URL, gate_skip

try:
    import requests
except ImportError:
    if gate_skip("requests not installed"):
        sys.exit(1)
    sys.exit(0)

from pii_guard import PiiPolicy, apply_policy, pii_kinds
from sage_guard import guard_text

# False-positive corpus: legitimate agent memory must not trip reject
CLEAN_SAMPLES = [
    "User prefers dark mode and vim keybindings",
    "Project deadline is 2026-06-28",
    "Run gate 10 before production cutover",
    "Version 2.0.0 shipped with HNSW index",
]

SENSITIVE_SAMPLES = [
    ("email", "Contact alice@example.com tomorrow"),
    ("ssn", "SSN 123-45-6789 on file"),
    ("ssn_spaced", "number 123 45 6789"),
    ("email_evasion", "reach alice [at] example [dot] com"),
    ("jwt", "bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJhIn0.sig"),
]


def test_guard_unit() -> int:
    print("[Gate 10] PII guard unit checks")
    for text in CLEAN_SAMPLES:
        kinds = pii_kinds(text)
        if kinds:
            print(f"  FAIL: false positive on clean text: {text!r} -> {kinds}")
            return 1
    print(f"  PASS: {len(CLEAN_SAMPLES)} clean samples")

    for label, text in SENSITIVE_SAMPLES:
        try:
            apply_policy(text, PiiPolicy.REJECT)
        except ValueError:
            print(f"  PASS: reject {label}")
            continue
        print(f"  FAIL: expected reject for {label}")
        return 1

    try:
        guard_text("Email bob@test.org", field="query")
    except ValueError:
        print("  PASS: sage_guard rejects email")
    else:
        print("  FAIL: sage_guard should reject email")
        return 1

    return 0


def test_feedback_http() -> int:
    api_key = os.getenv("SAGE_API_KEY", "")
    if not api_key:
        if gate_skip("SAGE_API_KEY not set (HTTP feedback PII path)"):
            return 1
        return 0

    try:
        requests.get(f"{BASE_URL}/health", timeout=5)
    except requests.RequestException as exc:
        if gate_skip(f"server not reachable ({exc})"):
            return 1
        return 0

    r = requests.post(
        f"{BASE_URL}/api/v1/memory/feedback",
        json={"query": "Customer email is alice@example.com"},
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=5,
    )
    if r.status_code != 422:
        print(f"  FAIL: feedback with email returned {r.status_code}, expected 422")
        return 1
    print("  PASS: feedback with email = 422")
    return 0


def main() -> int:
    if (rc := test_guard_unit()) != 0:
        return rc
    if (rc := test_feedback_http()) != 0:
        return rc
    print("[Gate 10] PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
