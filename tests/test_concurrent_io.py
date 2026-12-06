"""load_concurrent: strict JSON lines of concurrent failures (MOCK data)."""

import json
from datetime import datetime, timezone

import pytest

from witness.concurrent_io import ConcurrentFileError, load_concurrent

GOOD = {"failure_id": "MOCK-2", "repo": "MOCK/repo", "test_id": "t.py::test_b",
        "failed_at": "2026-12-01T10:00:00+00:00",
        "error_signature": "ConnectionError: MOCK registry timeout"}


def write(tmp_path, *lines):
    path = tmp_path / "concurrent.jsonl"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_good_lines_load_and_blank_lines_are_skipped(tmp_path):
    other = GOOD | {"failure_id": "MOCK-3"}
    [first, second] = load_concurrent(write(tmp_path, json.dumps(GOOD), "  ", json.dumps(other)))
    assert first.failure_id == "MOCK-2" and second.failure_id == "MOCK-3"
    assert first.failed_at == datetime(2026, 12, 1, 10, tzinfo=timezone.utc)


@pytest.mark.parametrize(("line", "message"), [
    ("{not json", "line 2: Expecting"),
    ("[1, 2]", "line 2: not a JSON object"),
    (json.dumps({k: v for k, v in GOOD.items() if k != "repo"}), "missing key(s): repo"),
    (json.dumps(GOOD | {"extra": "x"}), "unknown key(s): extra"),
    (json.dumps(GOOD | {"test_id": 7}), "test_id must be a non-empty string"),
    (json.dumps(GOOD | {"error_signature": " "}), "error_signature must be a non-empty"),
    (json.dumps(GOOD | {"failed_at": "yesterday"}), "failed_at is not ISO 8601"),
    (json.dumps(GOOD | {"failed_at": "2026-12-01T10:00:00"}), "failed_at needs a time zone"),
    (json.dumps(GOOD), "failure_id 'MOCK-2' repeated"),
])
def test_bad_line_stops_the_load_with_its_line_number(tmp_path, line, message):
    path = write(tmp_path, json.dumps(GOOD), line)
    with pytest.raises(ConcurrentFileError) as error:
        load_concurrent(path)
    assert message in str(error.value) and str(path) in str(error.value)


def test_missing_file_is_a_clear_error(tmp_path):
    with pytest.raises(ConcurrentFileError, match="cannot read"):
        load_concurrent(tmp_path / "absent.jsonl")
