"""PII / sensitive-data detection for SAGE store paths. Stdlib only."""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class PiiPolicy(str, Enum):
    """What to do on detection: OFF (report only), REJECT (raise), REDACT."""
    OFF = "off"
    REJECT = "reject"
    REDACT = "redact"


@dataclass(frozen=True)
class PiiHit:
    """One detection: kind + (start, end) span in the scanned text."""
    kind: str
    span: tuple[int, int]


# ponytail: regex heuristics — false positives possible; tune patterns per locale
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("phone", re.compile(r"\b(?:\+?1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?){2}\d{4}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("ssn", re.compile(r"\b\d{3}\s+\d{2}\s+\d{4}\b")),
    ("credit_card", re.compile(r"\b(?:\d{4}[- ]\d{4}[- ]\d{4}[- ]\d{1,4}|\d{4}[- ]\d{6}[- ]\d{5})\b")),
    ("credit_card", re.compile(r"\b\d{13,19}\b")),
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
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")),
)

_CONTEXT_SSN = re.compile(
    r"(?i)\b(?:ssn|social\s*security)\s*[#:=]?\s*(\d{9}|\d{3}[\s-]?\d{2}[\s-]?\d{4})"
)
_PEM_BLOCK = re.compile(
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]{0,8192}?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"
)

_REDACT_LABEL = {
    "email": "[REDACTED-EMAIL]",
    "phone": "[REDACTED-PHONE]",
    "ssn": "[REDACTED-SSN]",
    "credit_card": "[REDACTED-PAN]",
    "ipv4": "[REDACTED-IP]",
    "api_secret": "[REDACTED-SECRET]",
    "jwt": "[REDACTED-JWT]",
    "private_key": "[REDACTED-KEY]",
}


def _luhn_valid(digits: str) -> bool:
    """Luhn checksum for candidate card numbers — kills most false positives
    from the broad 13-19-digit pattern (timestamps, ids).
    """
    if not digits.isdigit() or not 13 <= len(digits) <= 19:
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _normalize_evasion(text: str) -> str:
    """Collapse common obfuscation patterns before a second scan pass."""
    out = text
    out = re.sub(r"(?i)\(at\)|\[at\]|\s+at\s+", "@", out)
    out = re.sub(r"(?i)\(dot\)|\[dot\]|\s+dot\s+", ".", out)
    out = re.sub(r"\s*@\s*", "@", out)
    out = re.sub(r"\s*\.\s*", ".", out)
    return out


def _merge_hits(hits: list[PiiHit]) -> list[PiiHit]:
    """Sort by span and coalesce overlaps so redaction never double-splices."""
    if not hits:
        return hits
    ordered = sorted(hits, key=lambda h: (h.span[0], h.span[1]))
    merged: list[PiiHit] = [ordered[0]]
    for hit in ordered[1:]:
        prev = merged[-1]
        if hit.span[0] <= prev.span[1]:
            merged[-1] = PiiHit(prev.kind, (prev.span[0], max(prev.span[1], hit.span[1])))
        else:
            merged.append(hit)
    return merged


def _find_context_ssn(text: str) -> list[PiiHit]:
    """SSNs the bare patterns miss: digits following an 'SSN'/'social
    security' cue, including unhyphenated 9-digit runs.
    """
    hits: list[PiiHit] = []
    for match in _CONTEXT_SSN.finditer(text):
        hits.append(PiiHit("ssn", match.span()))
    return hits


def _find_pem_blocks(text: str) -> list[PiiHit]:
    """PEM private-key blocks (bounded lookahead to cap regex work)."""
    return [PiiHit("private_key", m.span()) for m in _PEM_BLOCK.finditer(text)]


def _scan_patterns(text: str) -> list[PiiHit]:
    """One pass of all detectors over text; card hits are Luhn-filtered."""
    hits: list[PiiHit] = []
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(text):
            if kind == "credit_card":
                digits = re.sub(r"\D", "", match.group())
                if not _luhn_valid(digits):
                    continue
            hits.append(PiiHit(kind=kind, span=match.span()))
    hits.extend(_find_context_ssn(text))
    hits.extend(_find_pem_blocks(text))
    return hits


def _find_pii_with_source(text: str) -> tuple[str, list[PiiHit]]:
    """Detect PII and return (scanned_text, merged_hits).

    Hit spans are relative to ``scanned_text``. When the first (verbatim) pass
    finds nothing, a second pass runs over the evasion-normalized form and
    ``scanned_text`` is that normalized string. Any caller that redacts by span
    MUST redact against the returned ``scanned_text`` — redacting the original
    with normalized-pass spans misaligns them and can leave obfuscated PII
    exposed (e.g. "a [at] b [dot] com").
    """
    if not text:
        return text, []
    scanned = text
    hits = _scan_patterns(text)
    if not hits:
        scanned = _normalize_evasion(text)
        hits = _scan_patterns(scanned)
    return scanned, _merge_hits(hits)


def find_pii(text: str) -> list[PiiHit]:
    """Merged hits for text (verbatim pass, then evasion-normalized pass)."""
    return _find_pii_with_source(text)[1]


def pii_kinds(text: str) -> list[str]:
    """Sorted unique kinds present in text — the cheap yes/no+why check."""
    return sorted({h.kind for h in find_pii(text)})


def apply_policy(text: str, policy: PiiPolicy) -> tuple[str, list[str]]:
    """Return (possibly redacted text, pii kinds found). Raises ValueError if reject.

    REDACT redacts against the same text the spans were found in (see
    ``_find_pii_with_source``): for evasion-obfuscated PII the returned text is
    the normalized, redacted form, so the PII is actually removed rather than
    mangled at the wrong offsets.
    """
    scanned, hits = _find_pii_with_source(text)
    if not hits:
        return text, []

    kinds = sorted({h.kind for h in hits})
    if policy == PiiPolicy.OFF:
        return text, kinds
    if policy == PiiPolicy.REJECT:
        raise ValueError(f"PII detected ({', '.join(kinds)})")

    redacted = scanned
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
        ("ssn_spaced", "number 123 45 6789"),
        ("ssn_ctx", "social security 123456789"),
        ("email_evasion", "reach alice [at] example [dot] com"),
        ("jwt", "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc"),
        ("pan", "card 4111111111111111"),
    ]
    for name, text in samples:
        kinds = pii_kinds(text)
        assert (name == "clean") == (not kinds), (name, kinds)
    out, _ = apply_policy("Email bob@test.org please", PiiPolicy.REDACT)
    assert "[REDACTED-EMAIL]" in out and "@" not in out
    # Evasion-obfuscated PII must be fully removed in REDACT mode, not mangled at
    # the wrong offsets (spans come from the normalized pass).
    out, kinds = apply_policy("email me at bob (at) corp (dot) com thanks", PiiPolicy.REDACT)
    assert kinds == ["email"], kinds
    assert "[REDACTED-EMAIL]" in out
    assert "bob" not in out and "corp" not in out, out
    try:
        apply_policy("SSN 123-45-6789", PiiPolicy.REJECT)
        raise SystemExit("expected reject")
    except ValueError:
        pass
    print("pii_guard ok")
