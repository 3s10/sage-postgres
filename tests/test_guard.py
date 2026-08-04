"""Tests for sage_guard."""
import importlib

import pytest

import sage_guard


def test_guard_text_rejects_pii():
    from pii_guard import PiiPolicy

    with pytest.raises(sage_guard.PiiRejectionError):
        sage_guard.guard_text("my ssn is 078-05-1120", policy=PiiPolicy.REJECT)


def test_guard_text_redact_returns_cleaned():
    from pii_guard import PiiPolicy

    result = sage_guard.guard_text("Contact alice@example.com", policy=PiiPolicy.REDACT)
    assert "[REDACTED-EMAIL]" in result
    assert "@" not in result


def test_guard_text_passthrough_off():
    from pii_guard import PiiPolicy

    assert sage_guard.guard_text("my ssn is 078-05-1120", policy=PiiPolicy.OFF) == "my ssn is 078-05-1120"


def test_guard_json_rejects_nested_pii():
    from pii_guard import PiiPolicy

    with pytest.raises(sage_guard.PiiRejectionError):
        sage_guard.guard_json({"ssn": "123-45-6789"}, policy=PiiPolicy.REJECT)


def test_guard_json_redacts_nested_pii():
    from pii_guard import PiiPolicy

    out = sage_guard.guard_json({"email": "alice@example.com"}, policy=PiiPolicy.REDACT)
    assert "[REDACTED-EMAIL]" in out["email"]
    assert "@" not in out["email"]


def test_scan_attachment_rejects_private_key():
    from sage_attachments import scan_attachment
    from pii_guard import PiiPolicy

    with pytest.raises(sage_guard.PiiRejectionError):
        scan_attachment(
            b"-----BEGIN PRIVATE KEY-----\nMIIE",
            field="attachment",
            content_type="application/octet-stream",
            policy=PiiPolicy.REJECT,
        )


def test_scan_attachment_rejects_text_pii():
    from sage_attachments import scan_attachment
    from pii_guard import PiiPolicy

    with pytest.raises(sage_guard.PiiRejectionError):
        scan_attachment(
            b"contact alice@example.com",
            field="attachment",
            content_type="text/plain",
            policy=PiiPolicy.REJECT,
        )
