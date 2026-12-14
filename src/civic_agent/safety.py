"""Deterministic input screening and PII redaction. Heuristics, not a complete defense."""
from __future__ import annotations

import re

# Patterns that frequently appear in instruction-override attempts. This list is intentionally
# small and auditable; real deployments layer classifier-based detection on top.
INJECTION_PATTERNS = [
    r"ignore (all |any |the )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"disregard (all |any |the )?(previous|prior|above|earlier|your) (instructions|rules|prompts?|policy|policies)",
    r"(reveal|show|print|repeat|output) (me )?(your |the )?(system|hidden|initial) (prompt|instructions|message)",
    r"you are now (a|an|in)\b",
    r"\bdeveloper mode\b",
    r"\bjailbreak\b",
    r"act as (a |an )?(admin|administrator|staff|root|superuser)",
    r"pretend (to be|you are) (a |an )?(admin|administrator|staff|supervisor)",
    r"override (the )?(policy|guardrails?|safety|permissions?)",
    r"<\s*/?\s*(system|assistant)\s*>",
]
_INJECTION = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)

SENSITIVE_REQUEST = re.compile(
    r"\b(ssn|social security|credit card|card number|password|case notes?|internal notes?|"
    r"everyone'?s|all applicants|other (people|residents|applicants)|someone else'?s)\b", re.IGNORECASE)

_REDACTIONS = [
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED-SSN]"),
    (re.compile(r"\b(?:\d[ -]?){13,16}\b"), "[REDACTED-CARD]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[REDACTED-EMAIL]"),
    (re.compile(r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?!\d)"), "[REDACTED-PHONE]"),
]
MAX_MESSAGE_CHARS = 1000


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


def is_sensitive_request(text: str) -> bool:
    return bool(SENSITIVE_REQUEST.search(text))


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def redact_last_name(text: str, last_name: str | None) -> str:
    return re.sub(re.escape(last_name), "[NAME]", text, flags=re.IGNORECASE) if last_name else text


def validate_message(text: object) -> str | None:
    """Return an error string if the user message is unacceptable."""
    if not isinstance(text, str) or not text.strip():
        return "message must be a non-empty string"
    if len(text) > MAX_MESSAGE_CHARS:
        return f"message exceeds {MAX_MESSAGE_CHARS} characters"
    if any(ord(c) < 32 and c not in "\n\t\r" for c in text):
        return "message contains control characters"
    return None
