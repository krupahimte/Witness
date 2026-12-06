"""Model-based PII redaction, the second pass after witness.redaction.

`model_redact` takes text that has ALREADY been through
`witness.redaction.redact` (for example `FailureRecord.log_redacted`); it does
not run the local pass again, because that pass is not idempotent in its counts.
It sends the text to the `pii` model slot, keeps only spans that match the text
exactly, and replaces them with typed placeholders `<redacted:pii-<type>>`.

Decisions:
- Spans that touch a placeholder left by the local pass are ignored.
- Spans scoring below MIN_SCORE (0.5, not calibrated) are ignored. In the one
  recorded response the weakest true span scored 0.71.
- A span that is only a number literal on a Python assertion line (`assert ...`,
  `E   assert ...`, `AssertionError: ...`, `+  where ...`) is kept and counted as
  `pii_kept_assertion_number`. Assertion operands are what signature matching
  compares (the local pass keeps numbers for the same reason), and a number on
  such a line is far more often a test value than personal data. The cost: a
  phone number or ID written as a bare number in an assert stays visible.
- The model reads at most 384 tokens per item (models.json). The text is cut on
  line boundaries into pieces of at most CHUNK_CHARS characters, sent as one
  batch. The recorded call used 140 input tokens for 149 characters, so about
  one token per character is assumed. Whether SIE truncates or refuses longer
  items has not been checked; a line longer than CHUNK_CHARS is cut, which can
  split a value across pieces and leave part of it unredacted.
- When the model is not configured, unreachable, or its answer fails checks,
  the input is returned unchanged with `error` set; nothing is half-applied.
"""

import re
from collections.abc import Mapping
from typing import Self

from witness.sie.backend import Backend, ModelCall, ModelUnavailable
from witness.sie.models import PII, model_for

VERSION = "model-pii-v1"
MIN_SCORE = 0.5
CHUNK_CHARS = 300

_PLACEHOLDER = re.compile(r"<(?:redacted:[\w-]+|home|path|repo|credentials)>")
_ASSERT_LINE = re.compile(r"^\s*(?:E\s+)?(?:assert\b|AssertionError\b|\+\s+where\b)")
_NUMBER = re.compile(r"[-+]?(?:\d[\d_]*(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


class ModelRedaction(tuple):
    """(text, counts, call) that also carries `error` (None when the model ran)."""

    def __new__(cls, text: str, counts: dict[str, int], call: ModelCall | None,
                error: str | None = None) -> Self:
        self = super().__new__(cls, (text, counts, call))
        self.error = error
        return self

    text = property(lambda self: self[0])
    counts = property(lambda self: self[1])
    call = property(lambda self: self[2])


def chunks(text: str, size: int = CHUNK_CHARS) -> list[tuple[int, str]]:
    """(offset, piece) pieces of at most `size` characters, cut after newlines when possible."""
    out: list[tuple[int, str]] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            cut = text.rfind("\n", start, end)
            if cut < start:
                cut = text.rfind(" ", start, end)
            if cut >= start:
                end = cut + 1
        out.append((start, text[start:end]))
        start = end
    return out


def _slug(kind: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", kind.lower()).strip("-") or "unknown"


def _assertion_line(text: str, start: int) -> bool:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", start)
    return bool(_ASSERT_LINE.match(text[line_start:line_end if line_end >= 0 else None]))


def model_redact(text: str, backend: Backend, models: Mapping[str, str] | None,
                 *, min_score: float = MIN_SCORE) -> ModelRedaction:
    """Redact PII the local pass missed. See the module docstring for the rules."""
    if not text:
        return ModelRedaction(text, {}, None)
    try:
        model = model_for(models, PII)
        pieces = chunks(text)
        results, call = backend.extract(model, [piece for _, piece in pieces])
        if len(results) != len(pieces):
            raise ModelUnavailable("invalid model response: wrong number of results")
    except ModelUnavailable as error:
        return ModelRedaction(text, {}, None, f"model PII redaction skipped: {error}")

    protected = [m.span() for m in _PLACEHOLDER.finditer(text)]
    spans: list[tuple[int, int, str, float]] = []
    for (offset, piece), result in zip(pieces, results, strict=True):
        for entity in result.entities:
            start, end = entity.get("start"), entity.get("end")
            if not (isinstance(start, int) and isinstance(end, int) and 0 <= start < end
                    and piece[start:end] == entity.get("text")):
                return ModelRedaction(text, {}, call,
                                      "model PII redaction skipped: span does not match text")
            spans.append((offset + start, offset + end, str(entity.get("label")),
                          float(entity.get("score", 0.0))))

    counts: dict[str, int] = {}
    accepted: list[tuple[int, int, str]] = []
    for start, end, kind, score in sorted(spans, key=lambda s: (-s[3], s[0])):
        if score < min_score:
            continue
        if any(start < b and a < end for a, b in protected):
            continue
        if any(start < b and a < end for a, b, _ in accepted):
            continue
        if _NUMBER.fullmatch(text[start:end]) and _assertion_line(text, start):
            counts["pii_kept_assertion_number"] = counts.get("pii_kept_assertion_number", 0) + 1
            continue
        accepted.append((start, end, kind))

    redacted = text
    for start, end, kind in sorted(accepted, reverse=True):
        slug = _slug(kind)
        redacted = f"{redacted[:start]}<redacted:pii-{slug}>{redacted[end:]}"
        key = "pii_" + slug.replace("-", "_")
        counts[key] = counts.get(key, 0) + 1
    return ModelRedaction(redacted, counts, call)

