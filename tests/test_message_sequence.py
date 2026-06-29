"""Message sequence assignment under concurrency (M8)."""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

import pytest

DSN = os.environ.get("SAGE_TEST_DSN", os.environ.get("SAGE_DSN"))


@pytest.mark.skipif(DSN is None, reason="requires live DB")
def test_concurrent_append_assigns_unique_sequences(client, auth_headers):
    conv = client.post(
        "/api/v1/conversations",
        headers=auth_headers,
        json={"title": "seq-test", "source": "test"},
    )
    assert conv.status_code == 200
    conv_id = conv.json()["conversation_id"]

    def append_one(i: int):
        return client.post(
            f"/api/v1/conversations/{conv_id}/messages",
            headers=auth_headers,
            json={"role": "user", "content": f"message-{i}"},
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(append_one, range(4)))

    assert all(r.status_code == 200 for r in responses), [r.status_code for r in responses]
    seqs = sorted(r.json()["sequence_number"] for r in responses)
    assert seqs == [1, 2, 3, 4]
