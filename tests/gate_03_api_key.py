#!/usr/bin/env python3
"""Gate 03: API key authentication flow."""
import os
import sys

from helpers import BASE_URL, gate_skip

try:
    import requests
except ImportError:
    print("[Gate 03] SKIP: requests not installed")
    sys.exit(1 if gate_skip("requests not installed") else 0)

BASE = BASE_URL
VALID_KEY = os.getenv("SAGE_API_KEY", "")
EMBEDDING = [0.0] * 384


def test() -> int:
    print("[Gate 03] API Key Flow Test")

    try:
        r = requests.get(f"{BASE}/health", timeout=5)
    except requests.RequestException as exc:
        print(f"  SKIP: server not reachable ({exc})")
        return 1 if gate_skip(f"server not reachable ({exc})") else 0

    if r.status_code != 200:
        print(f"  FAIL: /health returned {r.status_code}")
        return 1
    print(f"  PASS: /health = {r.status_code}")

    body = {"embedding": EMBEDDING, "top_k": 1}

    r = requests.post(
        f"{BASE}/api/v1/memory/search",
        json=body,
        headers={"Authorization": "Bearer invalid-key-1234567890"},
        timeout=5,
    )
    if r.status_code != 401:
        print(f"  FAIL: Invalid key returned {r.status_code}, expected 401")
        return 1
    print("  PASS: Invalid key = 401")

    r = requests.post(f"{BASE}/api/v1/memory/search", json=body, timeout=5)
    if r.status_code != 401:
        print(f"  FAIL: Missing key returned {r.status_code}, expected 401")
        return 1
    print("  PASS: Missing key = 401")

    if VALID_KEY:
        r = requests.post(
            f"{BASE}/api/v1/memory/search",
            json=body,
            headers={"Authorization": f"Bearer {VALID_KEY}"},
            timeout=5,
        )
        if r.status_code not in (200, 400):
            print(f"  FAIL: Valid key returned {r.status_code}")
            return 1
        print(f"  PASS: Valid key = {r.status_code}")
    else:
        print("  SKIP: SAGE_API_KEY not set (valid-key path)")

    print("[Gate 03] PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(test())
