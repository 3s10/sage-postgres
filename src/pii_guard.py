"""PII / sensitive-data detection for SAGE store paths. Stdlib only."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class PiiPolicy(str, Enum):
    OFF = "off"
    REJECT = "reject"
    REDACT = "redact"


@dataclass(frozen=True)
class PiiHit:
    kind: str
    span: tuple[int, int]


# ponytail: regex heuristics — false positives possible; tune patterns per locale
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("phone", re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?){2}\d{4}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("credit_card", re.compile(r"\b(?:\d{4}[- ]\d{4}[- ]\d{4}[- ]\d{1,4}|\d{4}[- ]\d{6}[- ]\d{5})\b")),
    ("ipv4", re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d?\d)\b")),
    (
        "api_secret",
        re.compile(
            r"\b(?:sk-[A-Za-z0-9]{20,}|"
            r"AKIA[0-9A-Z]{16}|"
            r"ghp_[A-Za-z0-9]{36,}|"
            r"xox[baprs]-[A-Za-z0-9-]{10,})\b"
        ),
    ),
)

_REDACT_LABEL = {
    "email": "[REDACTED-EMAIL]",
    "phone": "[REDACTED-PHONE]",
    "ssn": "[REDACTED-SSN]",
    "credit_card": "[REDACTED-PAN]",
    "ipv4": "[REDACTED-IP]",
    "api_secret": "[REDACTED-SECRET]",
}


def find_pii(text: str) -> list[PiiHit]:
    if not text:
        return []
    hits: list[PiiHit] = []
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            if kind == "credit_card":
                digits = re.sub(r"\D", "", match.group())
                if len(digits) < 13 or len(digits) > 19:
                    continue
                # ponytail: no Luhn yet; grouped digits only reduces timestamp false positives
            hits.append(PiiHit(kind=kind, span=match.span()))
    return hits


def pii_kinds(text: str) -> list[str]:
    return sorted({h.kind for h in find_pii(text)})


def apply_policy(text: str, policy: PiiPolicy) -> tuple[str, list[str]]:
    """Return (possibly redacted text, pii kinds found). Raises ValueError if reject."""
    hits = find_pii(text)
    if not hits:
        return text, []

    kinds = sorted({h.kind for h in hits})
    if policy == PiiPolicy.OFF:
        return text, kinds
    if policy == PiiPolicy.REJECT:
        raise ValueError(f"PII detected ({', '.join(kinds)})")

    redacted = text
    for hit in sorted(hits, key=lambda h: h.span[0], reverse=True):
        start, end = hit.span
        label = _REDACT_LABEL.get(hit.kind, "[REDACTED]")
        redacted = redacted[:start] + label + redacted[end:]
    return redacted, kinds


if __name__ == "__main__":
    samples = [
        ("clean", "User prefers dark mode"),
        ("email", "Contact alice@example.com tomorrow"),
        ("ssn", "SSN 123-45-6789 on file"),
    ]
    for name, text in samples:
        kinds = pii_kinds(text)
        assert (name == "clean") == (not kinds), (name, kinds)
    out, _ = apply_policy("Email bob@test.org please", PiiPolicy.REDACT)
    assert "[REDACTED-EMAIL]" in out and "@" not in out
    try:
        apply_policy("SSN 123-45-6789", PiiPolicy.REJECT)
        raise SystemExit("expected reject")
    except ValueError:
        pass
    print("pii_guard ok")
