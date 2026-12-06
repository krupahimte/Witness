import json

import pytest

from eval.junit_cohort import dedupe, prepare, selected_provenance


def observation(identifier, path="copy-a.xml", locator="testcase[1]", timestamp="2026-12-06T10:00:00Z"):
    return dict(execution_id=identifier, repository="mock/cohort", commit="a"*40,
        test_id="tests/test_x.py::test_x", outcome="FAIL", source_metadata={"testsuite_timestamp": timestamp},
        provenance=dict(source="pytest-junit", artifact_uri=path, artifact_sha256="b"*64, record_locator=locator))


def test_copied_report_dedupes_per_locator_without_collapsing_tests_or_ids():
    a = observation("first-test")
    b = observation("second-test", locator="testcase[2]")
    copies = [observation("copied-first", "copy-b.xml"), observation("copied-second", "copy-b.xml", "testcase[2]")]
    kept, audit = dedupe([a, b, *copies])
    assert kept == [0, 1]
    assert audit["duplicate_observations"] == 2
    assert [a["execution_id"], b["execution_id"]] == ["first-test", "second-test"]
    with pytest.raises(ValueError, match="copied JUnit"):
        selected_provenance([a, *copies], ["first-test", "copied-first"])


def test_changed_run_or_missing_provenance_cannot_be_collapsed():
    original = observation("original")
    later = observation("later", timestamp="2026-12-06T11:00:00Z")
    missing = observation("missing", timestamp=None)
    kept, audit = dedupe([original, later, missing])
    assert kept == [0, 1, 2]
    assert audit["incomplete_or_non_junit_provenance"] == ["missing"]


def test_conflicting_same_run_metadata_is_refused():
    first, second = observation("first"), observation("copy", "copy-b.xml")
    second["commit"] = "c"*40
    with pytest.raises(ValueError, match="conflicting execution metadata"):
        dedupe([first, second])


def test_retained_rows_keep_bytes_ids_and_error_observations(tmp_path):
    first = observation("first")
    error = observation("setup-error", locator="testcase[2]")
    error["outcome"] = "UNKNOWN"
    source = tmp_path/"source.jsonl"
    lines = [json.dumps(row, indent=None).encode()+b"\r\n" for row in [first, error, observation("copy", "copy-b.xml")]]
    source.write_bytes(b"".join(lines))
    output = tmp_path/"prepared"
    audit = prepare(source, output)
    assert audit["retained_observations"] == 2
    assert (output/"observations.jsonl").read_bytes() == b"".join(lines[:2])


def test_two_distinct_failed_tests_from_one_run_are_valid_in_a_scored_cohort():
    rows = [observation("first"), observation("second", locator="testcase[2]")]
    assert len(selected_provenance(rows, ["first", "second"])) == 2
