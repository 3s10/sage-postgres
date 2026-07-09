"""PII guard bypass regression tests (H4)."""
import pytest

from pii_guard import PiiPolicy, apply_policy, pii_kinds, find_pii


@pytest.mark.parametrize(
    "text,expected_kind",
    [
        ("id 123 45 6789", "ssn"),
        ("social security 123456789", "ssn"),
        ("reach alice [at] example [dot] com", "email"),
        ("token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abc123sig", "jwt"),
        ("card 4111111111111111", "credit_card"),
        (
            "-----BEGIN PRIVATE KEY-----\nMIIE\n-----END PRIVATE KEY-----",
            "private_key",
        ),
    ],
)
def test_pii_detects_evasion_patterns(text, expected_kind):
    kinds = pii_kinds(text)
    assert expected_kind in kinds


def test_pii_rejects_bypass_samples():
    samples = [
        "mail bob [at] test [dot] org",
        "SSN on file: 123 45 6789",
    ]
    for text in samples:
        with pytest.raises(ValueError):
            apply_policy(text, PiiPolicy.REJECT)


def test_luhn_rejects_invalid_pan():
    assert "credit_card" not in pii_kinds("card 4111111111111112")


def test_clean_agent_memory_not_flagged():
    for text in (
        "User prefers dark mode and vim keybindings",
        "Project deadline is 2026-06-28",
        "Version 2.0.0 shipped with HNSW index",
    ):
        assert not find_pii(text)


def test_redact_evasion_obfuscated_email():
    out, kinds = apply_policy(
        "email me at bob (at) corp (dot) com thanks",
        PiiPolicy.REDACT,
    )
    assert kinds == ["email"]
    assert "[REDACTED-EMAIL]" in out
    assert "bob" not in out and "corp" not in out
