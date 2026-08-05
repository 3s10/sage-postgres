"""Unit tests for batch message append (no live DB)."""
from __future__ import annotations

import os

import pytest
from pydantic import ValidationError

os.environ.setdefault("SAGE_DSN", "postgresql://sage_app@localhost/sage")

from sage_mcp_server import BatchAppendMessagesRequest  # noqa: E402


def test_batch_request_requires_one_to_twenty():
    with pytest.raises(ValidationError):
        BatchAppendMessagesRequest(messages=[])
    ok = BatchAppendMessagesRequest(
        messages=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}]
    )
    assert len(ok.messages) == 2
    with pytest.raises(ValidationError):
        BatchAppendMessagesRequest(
            messages=[{"role": "user", "content": f"m{i}"} for i in range(21)]
        )
