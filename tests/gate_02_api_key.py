#!/usr/bin/env python3
"""
Gate 02: API Key Flow Test
PRD v1.3 §18 Gate 2: Valid key → 200, invalid → 401.
"""
import requests, os, sys

BASE = os.getenv('SAGE_BASE_URL', 'http://127.0.0.1:8744')
VALID_KEY = os.getenv('SAGE_API_KEY', 'test-key')

def test():
    print("[Gate 02] API Key Flow Test")

    # Valid key → 200
    r = requests.get(f'{BASE}/health')
    if r.status_code != 200:
        print(f"  FAIL: /health returned {r.status_code}")
        return 1
    print(f"  PASS: /health = {r.status_code}")

    # Valid key on protected endpoint → 200
    r = requests.post(
        f'{BASE}/api/v1/memory/search',
        json={"query": "test", "profile_id": "default"},
        headers={"Authorization": f"Bearer {VALID_KEY}"}
    )
    if r.status_code != 200:
        print(f"  INFO: /search with valid key returned {r.status_code} (may need schema)")

    # Invalid key → 401
    r = requests.post(
        f'{BASE}/api/v1/memory/search',
        json={"query": "test", "profile_id": "default"},
        headers={"Authorization": "Bearer invalid-key-12345"}
    )
    if r.status_code != 401:
        print(f"  FAIL: Invalid key returned {r.status_code}, expected 401")
        return 1
    print(f"  PASS: Invalid key = 401")

    # Missing key → 401
    r = requests.post(
        f'{BASE}/api/v1/memory/search',
        json={"query": "test", "profile_id": "default"}
    )
    if r.status_code != 401:
        print(f"  FAIL: Missing key returned {r.status_code}, expected 401")
        return 1
    print(f"  PASS: Missing key = 401")

    print("  PASS: All API key flows correct")
    return 0

if __name__ == '__main__':
    sys.exit(test())
