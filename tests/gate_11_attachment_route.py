#!/usr/bin/env python3
"""Gate 11: Attachment route requires message_id and rejects unknown messages."""
from __future__ import annotations

import os
import sys
import uuid

from helpers import BASE_URL, gate_skip

try:
    import requests
except ImportError:
    if gate_skip("requests not installed"):
        sys.exit(1)
    sys.exit(0)


def main() -> int:
    print("[Gate 11] Attachment Route Test")
    api_key = os.getenv("SAGE_API_KEY", "")
    if not api_key:
        if gate_skip("SAGE_API_KEY not set"):
            sys.exit(1)
        sys.exit(0)

    try:
        requests.get(f"{BASE_URL}/health", timeout=5)
    except requests.RequestException as exc:
        if gate_skip(f"server not reachable ({exc})"):
            sys.exit(1)
        sys.exit(0)

    conv_id = str(uuid.uuid4())
    msg_id = str(uuid.uuid4())
    import base64

    payload = {
        "content_type": "text/plain",
        "filename": "test.txt",
        "data": base64.b64encode(b"hello").decode(),
        "size_bytes": 5,
    }

    r = requests.post(
        f"{BASE_URL}/api/v1/conversations/{conv_id}/messages/{msg_id}/attachments",
        json=payload,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=5,
    )
    if r.status_code != 404:
        print(f"  FAIL: unknown message returned {r.status_code}, expected 404")
        sys.exit(1)
    print("  PASS: unknown message_id = 404")
    print("[Gate 11] PASSED")
    sys.exit(0)


if __name__ == "__main__":
    main()
