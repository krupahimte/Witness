"""Adversarial: can A's matcher tell apart failures that differ only in values?

Every pair is built through B's real path (JUnit XML -> TestExecutionRecord ->
extract -> FailureRecord) and A's RunResult.failure_signature. All data is MOCK.
xfail(strict) tests confirm a FINDING; remove the marker when it is fixed.
"""

import pytest

from witness.extraction import Episode, extract
from witness.ingestion import junit
from witness.schemas import FailureSignature, RunResult, StackFrame
from witness.signature import compare, from_record, from_run
from witness.verdict import sort_runs, verdict

COMMIT = "b46da782a7a051081fd51577749cfc0074db0cc6"
NODE = "tests/test_pay.py::test_single_charge"
FRAME = StackFrame(file="tests/test_pay.py", symbol="test_single_charge", line=12)


def mock_xml(actual: int, error_type: str = "AssertionError") -> bytes:
    """MOCK pytest long-style failure: the test expects exactly 2 charges."""
    line = f"assert {actual} == 2" if error_type == "AssertionError" else "charge gateway down"
    return (
        '<testsuite timestamp="2026-12-01T10:00:00+00:00">'
        f'<testcase classname="tests.test_pay" name="test_single_charge" nodeid="{NODE}">'
        f'<failure message="{line}">def test_single_charge(client):\n'
        "&gt;       assert charges(client) == 2\n"
        f"E       {error_type + ': ' if error_type != 'AssertionError' else ''}{line}\n\n"
        f"tests/test_pay.py:12: {error_type}</failure></testcase></testsuite>"
    ).encode()


def record_for(actual: int, error_type: str = "AssertionError"):
    (row,) = junit.read_report(mock_xml(actual, error_type), repository="mock/shop",
                               artifact_uri="mock://matching.xml", commit=COMMIT)
    episode = extract(row)
    assert isinstance(episode, Episode), episode
    return episode.record


def rerun(record, run_id: str, message: str | None, *, outcome: str = "failed",
          error_type: str = "AssertionError", frames=(FRAME,)) -> RunResult:
    signature = None if outcome != "failed" else FailureSignature(
        error_type=error_type, message=message, frames=list(frames))
    return RunResult(
        run_id=run_id, failure_id=record.failure_id, commit=COMMIT, test_id=record.test_id,
        axis="repeat", attempt=1, outcome=outcome, exit_status=0 if outcome == "passed" else 1,
        duration_s=0.1, output_tail="MOCK", failure_signature=signature)


def test_extraction_keeps_the_original_assertion_values():
    three, seven = record_for(3), record_for(7)
    assert three.error_signature == "AssertionError: assert 3 == 2"
    assert seven.error_signature == "AssertionError: assert 7 == 2"
    assert "assert 3 == 2" in three.log_redacted and "assert 7 == 2" in seven.log_redacted
    assert three.stack_frames == seven.stack_frames == [FRAME]


def test_same_values_match_through_the_real_path():
    record = record_for(3)
    assert compare(from_record(record), from_run(rerun(record, "r", "assert 3 == 2"))) == "match"


def test_different_exception_at_the_same_location_is_different():
    record = record_for(3)
    found = from_run(rerun(record, "r", "charge gateway down", error_type="RuntimeError"))
    assert compare(from_record(record), found) == "different"


@pytest.mark.xfail(strict=True, reason="FINDING-1: frame comparison ignores assertion values")
def test_frame_match_must_not_hide_different_assertion_values():
    record = record_for(3)
    found = from_run(rerun(record, "r", "assert 7 == 2"))
    assert compare(from_record(record), found) == "different"  # observed: "match"


@pytest.mark.xfail(strict=True, reason="FINDING-2: message fallback normalizes numbers away")
def test_message_fallback_must_not_hide_different_assertion_values():
    record = record_for(3).model_copy(update={"stack_frames": []})
    found = from_run(rerun(record, "r", "assert 7 == 2", frames=()))
    assert compare(from_record(record), found) == "different"  # observed: "message_match"


def test_observed_value_blind_match_reaches_the_verdict(rules):
    """Records exactly what the engine does today with a value-blind match."""
    record = record_for(3)
    runs = [rerun(record, "pass-1", None, outcome="passed"),
            rerun(record, "fail-1", "assert 7 == 2"),
            rerun(record, "fail-2", "assert 7 == 2")]
    assert [r.run_id for r in sort_runs(record, runs).matching] == ["fail-1", "fail-2"]
    result = verdict(record, runs, rules)
    assert (result.verdict, result.action, result.fail_count) == ("flake", "quarantine_pr", 2)


@pytest.mark.xfail(strict=True, reason="FINDING-1: value-blind match yields a quarantine PR")
def test_different_values_must_not_produce_a_quarantine(rules):
    record = record_for(3)
    runs = [rerun(record, "pass-1", None, outcome="passed"),
            rerun(record, "fail-1", "assert 7 == 2"),
            rerun(record, "fail-2", "assert 7 == 2")]
    assert verdict(record, runs, rules).action != "quarantine_pr"
