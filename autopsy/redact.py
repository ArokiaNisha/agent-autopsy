"""Secret / PII redaction. Runs on the server BEFORE any pasted text is sent to the model.

Best-effort filter built from regular expressions. It will miss some secrets and may mask a few
harmless strings. See "Known limitations" in the README.
"""
from __future__ import annotations

import re
from typing import Callable

PLACEHOLDER = {
    "private_key": "[REDACTED_PRIVATE_KEY]",
    "bearer_token": "[REDACTED_TOKEN]",
    "api_key": "[REDACTED_API_KEY]",
    "aws_key": "[REDACTED_AWS_KEY]",
    "secret_value": "[REDACTED_SECRET]",
    "email": "[REDACTED_EMAIL]",
    "phone": "[REDACTED_PHONE]",
}

_F = re.ASCII


def _const(kind: str) -> Callable[[re.Match], str]:
    return lambda _m: PLACEHOLDER[kind]


def _bearer(m: re.Match) -> str:
    return m.group(1) + PLACEHOLDER["bearer_token"]


def _secret_value(m: re.Match) -> str:
    prefix, value = m.group(1), m.group(2)
    quote = value[0] if value[0] in "\"'" else ""
    return prefix + quote + PLACEHOLDER["secret_value"] + quote


# Order matters: specific patterns first, broad ones (email, phone) last.
RULES: list[tuple[str, re.Pattern, Callable[[re.Match], str]]] = [
    (
        "private_key",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", _F),
        _const("private_key"),
    ),
    # "Bearer abc123..." needs 16+ token characters, so plain words like "Bearer authentication" are kept.
    ("bearer_token", re.compile(r"\b(Bearer\s+)[A-Za-z0-9._~+/=-]{16,}", _F | re.I), _bearer),
    # OpenAI-style sk-..., bc_live_/bc_test_..., GitHub ghp_/github_pat_..., Slack xox?-...
    (
        "api_key",
        re.compile(
            r"\b(?:sk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}|bc_(?:live|test)_[A-Za-z0-9]{8,}"
            r"|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[abprs]-[A-Za-z0-9-]{10,})",
            _F,
        ),
        _const("api_key"),
    ),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", _F), _const("aws_key")),
    # password=..., "password": "...", aws_secret_access_key = ..., api_key: ..., access_token=...
    # The key name must be followed by = or :, so prose like "the password field is required" is kept.
    # A value starting with { or [ is never masked, so JSON schemas and tool calls stay valid JSON.
    (
        "secret_value",
        re.compile(
            r"""\b((?:password|passwd|pwd|secret|client[_-]?secret|api[_-]?key|apikey|access[_-]?token"""
            r"""|auth[_-]?token|aws[_-]?secret[_-]?access[_-]?key)["']?\s*[=:]\s*)"""
            r"""(?![{\[])("[^"\n]*"|'[^'\n]*'|[^\s,;&}\])"']+)""",
            _F | re.I,
        ),
        _secret_value,
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b", _F),
        _const("email"),
    ),
    # International (+91 98765 43210), Indian mobile (10 digits starting 6-9), US style (415-555-0132).
    # Deliberately narrow so dates, prices and IDs like ORD-10482 or 2026-11-16 are not touched.
    (
        "phone",
        re.compile(
            r"(?<![\w.-])(?:\+\d{1,3}[\s-]?(?:\(?\d{2,5}\)?[\s-]?)\d{3,5}[\s-]?\d{3,5}"
            r"|[6-9]\d{9}|\d{3}[-.\s]\d{3}[-.\s]\d{4})(?![\w-])",
            _F,
        ),
        _const("phone"),
    ),
]


def redact_text(text: str | None) -> tuple[str, dict[str, int]]:
    """Redact one string. Returns (clean_text, counts_by_type)."""
    out = text if isinstance(text, str) else ""
    counts: dict[str, int] = {}
    for kind, pattern, repl in RULES:
        out, n = pattern.subn(repl, out)
        if n:
            counts[kind] = counts.get(kind, 0) + n
    return out, counts


def redact_fields(fields: dict[str, str]) -> tuple[dict[str, str], dict]:
    """Redact every field. Returns (clean_fields, {applied, total, counts})."""
    clean: dict[str, str] = {}
    counts: dict[str, int] = {}
    for key, value in fields.items():
        clean[key], c = redact_text(value)
        for kind, n in c.items():
            counts[kind] = counts.get(kind, 0) + n
    total = sum(counts.values())
    return clean, {"applied": total > 0, "total": total, "counts": counts}
