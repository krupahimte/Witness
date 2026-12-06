"""Read concurrent failures for the infra rule from a JSON lines file.

One JSON object per line, exactly these keys (strings, none empty):
    failure_id, repo, test_id, failed_at, error_signature
failed_at is ISO 8601 with a time zone. Lines that are only whitespace are
skipped. Any other problem (bad JSON, missing or extra key, wrong type, no time
zone, a repeated failure_id) stops the load with ConcurrentFileError naming
the file and line: nothing is silently dropped.
"""

import json
from datetime import datetime
from pathlib import Path

from witness.infra import Concurrent

FIELDS = ("failure_id", "repo", "test_id", "failed_at", "error_signature")


class ConcurrentFileError(ValueError):
    """The concurrent-failures file is missing or has a bad line."""


def _parse(data: object) -> Concurrent:
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    missing = [key for key in FIELDS if key not in data]
    extra = sorted(set(data) - set(FIELDS))
    if missing:
        raise ValueError(f"missing key(s): {', '.join(missing)}")
    if extra:
        raise ValueError(f"unknown key(s): {', '.join(extra)}")
    for key in FIELDS:
        if not isinstance(data[key], str) or not data[key].strip():
            raise ValueError(f"{key} must be a non-empty string")
    try:
        when = datetime.fromisoformat(data["failed_at"])
    except ValueError:
        raise ValueError(f"failed_at is not ISO 8601: {data['failed_at']!r}") from None
    if when.tzinfo is None:
        raise ValueError("failed_at needs a time zone")
    return Concurrent(data["failure_id"], data["repo"], data["test_id"], when,
                      data["error_signature"])


def load_concurrent(path: Path | str) -> list[Concurrent]:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ConcurrentFileError(f"{path}: cannot read ({type(error).__name__})") from None
    out: list[Concurrent] = []
    seen: set[str] = set()
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = _parse(json.loads(line))
        except ValueError as error:  # json.JSONDecodeError is a ValueError
            raise ConcurrentFileError(f"{path} line {number}: {error}") from None
        if item.failure_id in seen:
            raise ConcurrentFileError(
                f"{path} line {number}: failure_id {item.failure_id!r} repeated")
        seen.add(item.failure_id)
        out.append(item)
    return out
