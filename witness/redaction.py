"""Local redaction applied before any failure text leaves the machine.

Removes credentials and personal or machine-specific paths. Numbers, assertion
operands and repository-relative paths are kept because matching needs them.
This is a deterministic first pass; model-based PII redaction is a later stage.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

VERSION = "local-redaction-v2"

# Order matters: whole secrets first, then paths, then the generic patterns.
_SECRETS: list[tuple[str, re.Pattern[str], str]] = [
    ("private_key", re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S
    ), "<redacted:private-key>"),
    ("token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"),
     "<redacted:token>"),
    ("token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "<redacted:token>"),
    ("token", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "<redacted:token>"),
    ("token", re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"), "<redacted:token>"),
    ("url_credentials", re.compile(r"(?P<keep>\b[a-z][a-z0-9+.-]*://)[^\s/:@]+:[^\s/@]+@"),
     r"\g<keep><redacted:credentials>@"),
    ("auth_header", re.compile(
        r"(?i)(?P<keep>\bauthorization\b['\"]?\s*[:=]\s*['\"]?(?:bearer|basic|token)\s+)"
        r"[^\s'\"]+"
    ), r"\g<keep><redacted:token>"),
    # Whole cookie value, but only when it has the name=value shape.
    ("cookie", re.compile(
        r"(?i)(?P<keep>\b(?:set-)?cookie\b['\"]?\s*:\s*['\"]?)(?=[^\s=;'\"]+=)[^'\"\r\n]+"
    ), r"\g<keep><redacted:cookie>"),
    # The key may follow or precede "_" (DB_PASSWORD, access_token), not a letter or
    # digit. The value stops at whitespace, quotes and , ; & ) ] } to keep structure.
    ("assignment", re.compile(
        r"(?i)(?P<keep>(?<![A-Za-z0-9])(?:password|passwd|pwd|secret|token|api[_-]?key"
        r"|access[_-]?key|client[_-]?secret|private[_-]?key)(?![A-Za-z0-9])['\"]?\s*"
        r"(?<![=!<>])[:=](?!=)\s*['\"]?)"
        r"[^\s'\",;&)\]}]+"
    ), r"\g<keep><redacted:secret>"),
]

_PATHS: list[tuple[str, re.Pattern[str], str]] = [
    # C:\Users\<name>, also escaped as C:\\Users\\<name> inside a repr.
    ("home_path", re.compile(r"(?i)\b[A-Z]:(?:\\{1,2}|/)(?:Users|Documents and Settings)"
                             r"(?:\\{1,2}|/)[^\\/\r\n'\"<>]+"), "<home>"),
    ("home_path", re.compile(r"(?<![\w.])/(?:home|Users)/[^/\s'\"<>]+"), "<home>"),
    # Any other absolute Windows directory: keep only the file name.
    ("absolute_path", re.compile(r"(?i)\b[A-Z]:(?:\\{1,2}|/)(?:[^\\/\s'\"<>:]+(?:\\{1,2}|/))*"),
     "<path>/"),
]

_EMAIL = re.compile(r"\b[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+\b")


@dataclass(frozen=True)
class Redacted:
    text: str
    counts: dict[str, int] = field(default_factory=dict)


def redact(text: str, *, repo_root: str | None = None) -> Redacted:
    """Return the redacted text and how many replacements of each kind were made."""
    counts: Counter[str] = Counter()

    def apply(kind: str, pattern: re.Pattern[str], replacement: str, value: str) -> str:
        value, number = pattern.subn(replacement, value)
        counts[kind] += number
        return value

    for kind, pattern, replacement in _SECRETS:
        text = apply(kind, pattern, replacement, text)
    if repo_root:
        # The checkout itself becomes the repository root marker.
        root = repo_root.rstrip("\\/")
        variants = {root, root.replace("\\", "/"), root.replace("\\", "\\\\")}
        for variant in sorted(variants, key=len, reverse=True):
            pattern = re.compile(re.escape(variant) + r"(?:\\{1,2}|/)?", re.I)
            text = apply("repo_root", pattern, "<repo>/", text)
    for kind, pattern, replacement in _PATHS:
        text = apply(kind, pattern, replacement, text)
    text = apply("email", _EMAIL, "<redacted:email>", text)
    return Redacted(text, {kind: number for kind, number in counts.items() if number})
