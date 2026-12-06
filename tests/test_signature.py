"""Risk: an unrelated failure is counted as a reproduction of the original."""

from datetime import UTC, datetime

import pytest

from witness.schemas import FailureRecord, RunResult
from witness.signature import (
    Frame, Signature, compare, from_record, from_run, same_failure,
)

TEST = Frame("tests/test_sync.py", "test_upload", 12)
HELPER = Frame("tests/helpers.py", "check", 2)
CLIENT = Frame("src/client.py", "Client.send", 40)


def sig(error_type="AssertionError", message="", *frames):
    return Signature(error_type, message, tuple(frames))


@pytest.mark.parametrize("original,rerun,expected", [
    # Same type and path: a real reproduction.
    (sig("AssertionError", "", TEST), sig("AssertionError", "", TEST, HELPER), "match"),
    # Same path, changed value: a different symptom (Person B's FINDING-1).
    (sig("AssertionError", "assert 3 == 2", TEST),
     sig("AssertionError", "assert 7 == 2", TEST), "different"),
    (sig("AssertionError", "assert 3 == 2", TEST),
     sig("AssertionError", "assert  3 == 2", TEST), "match"),
    # A message missing on one side can't contradict the path.
    (sig("AssertionError", "", TEST), sig("AssertionError", "assert 3 == 2", TEST), "match"),
    # Person B's case: the rerun hit a network error instead.
    (sig("AssertionError", "", TEST), sig("ConnectionError", "", CLIENT), "different"),
    # Same type, but a different place in the code.
    (sig("AssertionError", "", TEST),
     sig("AssertionError", "", Frame("tests/test_sync.py", "test_upload", 15)), "different"),
    # Path steps must appear in the same order.
    (sig("AssertionError", "", TEST, HELPER), sig("AssertionError", "", HELPER, TEST),
     "different"),
    # A short class name matches the full one; two full names must be equal.
    (sig("ConnectionError", "", CLIENT),
     sig("requests.exceptions.ConnectionError", "", CLIENT), "match"),
    (sig("a.ConnectionError", "", CLIENT), sig("b.ConnectionError", "", CLIENT),
     "different"),
    # The probe may give the qualified name where Person B gave the short one.
    (sig("ValueError", "", Frame("src/client.py", "send", 40)),
     sig("ValueError", "", CLIENT), "match"),
    # No path: the message decides. Addresses are ignored, numbers are not
    # (Person B's FINDING-2).
    (sig("KeyError", "missing 3 at 0xAB"), sig("KeyError", "missing 3 at 0xCD"),
     "message_match"),
    (sig("AssertionError", "assert 3 == 2"), sig("AssertionError", "assert 7 == 2"),
     "different"),
    (sig("KeyError", "missing name"), sig("KeyError", "missing email"), "different"),
    # Not enough to compare: never counts as a match.
    (sig("AssertionError", ""), sig("AssertionError", ""), "cant_tell"),
    (sig("AssertionError", "", TEST), sig("AssertionError", "boom"), "cant_tell"),
    (sig(None, "", TEST), sig("AssertionError", "", TEST), "cant_tell"),
])
def test_compare(original, rerun, expected):
    assert compare(original, rerun) == expected


def test_original_is_read_from_the_failure_record():
    record = FailureRecord(
        failure_id="f1", repo="o/r", commit="abc123", test_id="t.py::test_x",
        failed_at=datetime(2026, 12, 1, tzinfo=UTC),
        error_signature="AssertionError: expected 3 got 2: details",
        stack_frames=[{"file": "src/cache.py", "symbol": "Cache.evict", "line": 88}],
        log_redacted="", infra_signal=False,
    )
    assert from_record(record) == Signature(
        "AssertionError", "expected 3 got 2: details",
        (Frame("src/cache.py", "Cache.evict", 88),),
    )
    odd = record.model_copy(update={"error_signature": "test crashed badly"})
    assert from_record(odd).error_type is None  # unreadable type: can't tell
    exact = odd.model_copy(update={"error_type": "RuntimeError"})
    assert from_record(exact) == Signature(
        "RuntimeError", "test crashed badly", (Frame("src/cache.py", "Cache.evict", 88),)
    )


def test_rerun_details_are_read_only_from_failed_runs():
    data = dict(
        run_id="r1", failure_id="f1", commit="abc123", test_id="t.py::test_x",
        axis="repeat", attempt=1, duration_s=0.1, output_tail="",
    )
    found = {"error_type": "KeyError", "message": "'a'",
             "frames": [{"file": "t.py", "symbol": "test_x", "line": 4}]}
    failed = RunResult(**data, outcome="failed", exit_status=1, failure_signature=found)
    assert from_run(failed) == Signature("KeyError", "'a'", (Frame("t.py", "test_x", 4),))
    assert from_run(RunResult(**data, outcome="passed", exit_status=0)) is None


def test_reruns_must_share_the_full_path_to_be_the_same_failure():
    first = sig("AssertionError", "", TEST, HELPER)
    other_call = sig("AssertionError", "", Frame("tests/test_sync.py", "test_upload", 13), HELPER)
    assert same_failure(first, sig("AssertionError", "x", TEST, HELPER))
    assert not same_failure(first, other_call)
    assert not same_failure(sig("AssertionError"), sig("AssertionError"))  # no path
