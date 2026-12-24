"""Mask secrets and personal data before anything else sees them.

Placeholders are stable within one run ([EMAIL_1] is always the same address),
so the agent can still correlate actors without learning who they are.
"""

from __future__ import annotations

import re

# Names of columns or JSON keys whose values identify a person.
PERSONAL_FIELD = re.compile(
    r"(?i)(^|_)(e?mail|phone|mobile|first_?name|last_?name|full_?name|customer_?name|recipient_?name|"
    r"contact_?name|street|address|dob|birth_?date|ssn|aadhaar|pan_?number|passport)(_|$)"
)

_SECRET_KEY = (
    r"(?:password|passwd|pwd|secret|client_secret|private_key|api[_-]?key|access[_-]?key|"
    r"token|auth[_-]?token|credential|connection_string)"
)

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)),
    ("JWT", re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}")),
    (
        "SECRET",
        re.compile(
            r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|"
            r"AIza[\w-]{30,}|ya29\.[\w-]{20,}|A[KS]IA[A-Z0-9]{16}|xox[abprs]-[\w-]{10,})"
        ),
    ),
]
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+([\w.~+/=-]{12,})")
_URL_LOGIN = re.compile(r"\b(\w{1,20}://)([^\s/:@]{1,200}):([^\s/@]{1,400})@")
_KEY_VALUE = re.compile(
    rf"(?i)((?<![\w-])[\w-]{{0,40}}?{_SECRET_KEY}[\"']?\s*[:=]\s*[\"']?)(?!\[|\$\{{|projects/|vault:|secret:|null\b|none\b|true\b|false\b)"
    r"([^\s\"',;}\]]{8,})"
)
_PERSONAL_KEY_VALUE = re.compile(
    r"(?i)([\"']?\b(?:customer_?name|recipient_?name|first_?name|last_?name|full_?name|contact_?name|street|address)"
    r"[\"']?\s*[:=]\s*)(\"[^\"\n]*\"|'[^'\n]*'|(?!\[)[^\s,;}\]]+)"
)
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,6}\b")
_PHONE = re.compile(r"(?<![\w.])(?:\+\d{1,3}[ -]?\d{2,5}[ -]?\d{3,5}(?:[ -]?\d{2,5})?|[6-9]\d{9})(?![\w.:])")
_CARD = re.compile(r"(?<![\w.])\d(?:[ -]?\d){12,18}(?![\w.])")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


class Masker:
    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], str] = {}
        self._counts: dict[str, int] = {}

    def placeholder(self, kind: str, value: str) -> str:
        key = (kind, value)
        if key not in self._seen:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            self._seen[key] = f"[{kind}_{self._counts[kind]}]"
        return self._seen[key]

    @property
    def counts(self) -> dict[str, int]:
        """Distinct values masked, by kind."""
        return dict(self._counts)

    def _email(self, m: re.Match[str]) -> str:
        # Service accounts are machine identities and often the subject of the incident.
        if m[0].endswith(".gserviceaccount.com"):
            return m[0]
        return self.placeholder("EMAIL", m[0].lower())

    def _card(self, m: re.Match[str]) -> str:
        digits = re.sub(r"\D", "", m[0])
        return self.placeholder("CARD", digits) if _luhn(digits) else m[0]

    def mask(self, text: str) -> str:
        for kind, pattern in _PATTERNS:
            text = pattern.sub(lambda m, k=kind: self.placeholder(k, m[0]), text)
        text = _URL_LOGIN.sub(lambda m: f"{m[1]}{self.placeholder('SECRET', m[2] + ':' + m[3])}@", text)
        text = _BEARER.sub(lambda m: f"{m[1]} {self.placeholder('SECRET', m[2])}", text)
        text = _KEY_VALUE.sub(lambda m: m[1] + self.placeholder("SECRET", m[2]), text)
        text = _PERSONAL_KEY_VALUE.sub(lambda m: m[1] + self.placeholder("PERSON", m[2].strip("\"'")), text)
        text = _EMAIL.sub(self._email, text)
        text = _CARD.sub(self._card, text)
        return _PHONE.sub(lambda m: self.placeholder("PHONE", m[0]), text)
