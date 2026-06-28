#!/usr/bin/env python3
"""
Gate 08: Health/Readiness Probe Test
PRD v1.3 §18 Gate 8: /health returns 200, response time < 100ms.
"""
import os
import sys
import time

from helpers import BASE_URL, gate_skip

try:
    import requests
except ImportError:
    print("[Gate 08] SKIP: requests not installed")
    sys.exit(1 if gate_skip("requests not installed") else 0)

BASE = BASE_URL
MAX_MS = 100

def test():
    print("[Gate 08] Health/Readiness Probe Test")

    start = time.time()
    try:
        r = requests.get(f'{BASE}/health', timeout=5)
    except requests.exceptions.ConnectionError:
        return 1 if gate_skip("SAGE MCP server not reachable") else 0
    elapsed_ms = (time.time() - start) * 1000

    if r.status_code != 200:
        print(f"  FAIL: /health returned {r.status_code}, expected 200")
        return 1

    if 'status' not in r.json():
        print("  FAIL: /health response missing 'status' field")
        return 1

    if elapsed_ms > MAX_MS:
        print(f"  FAIL: /health took {elapsed_ms:.1f}ms (target: <{MAX_MS}ms)")
        return 1

    print(f"  PASS: /health = 200, {elapsed_ms:.1f}ms, status={r.json()['status']}")
    return 0

if __name__ == '__main__':
    sys.exit(test())
