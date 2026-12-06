import hashlib
import json
from xml.etree.ElementTree import ParseError

import pytest
from pydantic import ValidationError

from witness.ingestion import junit, test_flare
from witness.ingestion.__main__ import main
from witness.ingestion.models import TestExecutionRecord as ExecutionRecord, deduplicate

XML = b"""<testsuites><testsuite timestamp="2026-05-27T14:10:04Z">
  <testcase classname="tests.test_demo" name="test_pass[one]" time="0.15" />
  <testcase classname="tests.test_demo" name="test_fail" time="0.2">
    <failure message="assert 0 == 1" type="AssertionError">File demo.py:3
AssertionError</failure>
  </testcase>
  <testcase classname="tests.test_demo" name="test_skip"><skipped message="disabled" /></testcase>
  <testcase classname="tests.test_demo" name="test_setup"><error message="setup failed">trace</error></testcase>
</testsuite></testsuites>"""

# Minimized from Test-flare's home-assistant/core dev.json, run 26516507327.
FLARE = [{
    "run_id": 26516507327,
    "run_attempt": 2,
    "created_at": "2026-05-27T14:10:04Z",
    "failed_tests": {
        "tests/components/history/test_websocket_api.py::test_overflow_queue": {
            "introduced_in": "5ff0479c16c121af2c79f28e4243c13daec7cd24",
            "passes": 69,
            "failures": 1,
        },
    },
    "pull_request": {"merge_sha": "85491f0bad3577124a10ce7f71e1bd03bb2f6b0e"},
}]


def test_junit_outcomes_traceback_and_provenance():
    rows = junit.read_report(
        XML, repository="https://github.com/Owner/Repo/", artifact_uri="archive",
        artifact_member="run-01/report.xml",
    )
    assert [row.outcome for row in rows] == ["PASS", "FAIL", "SKIP", "UNKNOWN"]
    assert rows[0].duration_s == 0.15
    assert rows[0].repository == "owner/repo"
    assert rows[0].identity_kind == "junit"
    assert rows[0].provenance.native_identity["name"] == "test_pass[one]"
    assert rows[0].provenance.artifact_member == "run-01/report.xml"
    assert rows[0].provenance.artifact_sha256 == hashlib.sha256(XML).hexdigest()
    assert rows[0].provenance.record_locator == "testcase[1]"
    assert rows[1].failure_details.message == "assert 0 == 1"
    assert rows[1].failure_details.type == "AssertionError"
    assert rows[1].failure_details.traceback == "File demo.py:3\nAssertionError"
    assert rows[3].source_metadata["xml_status"] == "error"
    assert rows[3].failure_details.message == "setup failed"
    assert rows[2].duration_s is None
    assert all(
        row.timestamp is row.commit is row.attempt is row.run_id is row.environment
        is row.execution_order is row.failure_id is None for row in rows
    )
    assert ExecutionRecord.model_validate_json(rows[1].model_dump_json()) == rows[1]


def test_junit_deduplication_preserves_reports_and_repositories():
    rows = junit.read_report(XML, repository="owner/repo", artifact_uri="one.xml")
    repeated = junit.read_report(XML, repository="owner/repo", artifact_uri="one.xml")
    other_report = junit.read_report(XML, repository="owner/repo", artifact_uri="two.xml")
    other_repository = junit.read_report(XML, repository="other/repo", artifact_uri="one.xml")
    assert len(deduplicate(rows + repeated + other_report + other_repository)) == 12
    assert other_report[0].test_id == rows[0].test_id
    assert other_report[0].execution_id != rows[0].execution_id
    assert other_repository[0].execution_id != rows[0].execution_id
    with pytest.raises(ValueError, match="conflicting observations"):
        deduplicate([rows[0], rows[0].model_copy(update={"commit": "1234567"})])


def test_same_test_can_pass_and_fail_in_distinct_report_members():
    passed = b'<testsuite><testcase classname="test_demo" name="test_x" /></testsuite>'
    failed = b'<testsuite><testcase classname="test_demo" name="test_x"><failure /></testcase></testsuite>'
    context = {"repository": "owner/repo", "artifact_uri": "archive.zip"}
    rows = deduplicate(
        junit.read_report(passed, artifact_member="first.xml", **context)
        + junit.read_report(failed, artifact_member="second.xml", **context)
    )
    assert len({row.test_id for row in rows}) == 1
    assert [row.outcome for row in rows] == ["PASS", "FAIL"]


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"<testsuite>", ParseError),
        (b"<html />", ValueError),
        (b"<testsuite><testcase /></testsuite>", ValueError),
        (b'<testsuite><testcase name="test" time="-1" /></testsuite>', ValidationError),
        (b'<testsuite><testcase name="t"><error/><skipped/></testcase></testsuite>', ValueError),
        (b"<!DOCTYPE testsuite><testsuite />", ValueError),
    ],
)
def test_invalid_junit(data, error):
    with pytest.raises(error):
        junit.read_report(data, repository="owner/repo", artifact_uri="report.xml")


def test_failure_episode_link_is_optional_and_only_allowed_for_fail():
    passed, failed, *_ = junit.read_report(XML, repository="owner/repo", artifact_uri="one.xml")
    linked = ExecutionRecord.model_validate(failed.model_dump() | {"failure_id": "episode-1"})
    assert linked.failure_id == "episode-1"
    with pytest.raises(ValidationError, match="requires a FAIL"):
        ExecutionRecord.model_validate(passed.model_dump() | {"failure_id": "episode-1"})


def test_flare_keeps_workflow_attempt_and_reproduction_counts():
    data = json.dumps(FLARE).encode()
    (observed,) = test_flare.read_report(
        data, repository="home-assistant/core", artifact_uri="dev.json",
        verified_attempt_one_logs=True,
    )
    assert observed.outcome == "FAIL"
    assert observed.run_id == "26516507327"
    assert observed.attempt == 1
    assert observed.source_metadata["workflow"]["run_attempt"] == 2
    assert observed.source_metadata["workflow"]["created_at"] == FLARE[0]["created_at"]
    assert observed.source_metadata["failed_test"]["passes"] == 69
    assert observed.source_metadata["failed_test"]["failures"] == 1
    assert observed.commit == FLARE[0]["pull_request"]["merge_sha"]
    assert observed.timestamp is observed.failure_id is None
    repeated = test_flare.read_report(
        data, repository="home-assistant/core", artifact_uri="dev.json",
        verified_attempt_one_logs=True,
    )
    assert deduplicate([observed, *repeated]) == [observed]
    (unknown,) = test_flare.read_report(
        data, repository="home-assistant/core", artifact_uri="dev.json",
    )
    assert unknown.attempt is unknown.commit is None
    assert unknown.source_metadata["workflow"]["run_attempt"] == 2


@pytest.mark.parametrize("data", [
    b"{}", b"[", b'[{"run_id":true,"failed_tests":{}}]',
    b'[{"run_id":1,"run_id":2,"failed_tests":{}}]',
    b'[{"run_id":1,"failed_tests":{"tests/a.py::test_x":{"passes":-1}}}]',
])
def test_invalid_flare(data):
    with pytest.raises(ValueError):
        test_flare.read_report(data, repository="owner/repo", artifact_uri="dev.json")


def test_cli_keeps_multiple_reports_with_identical_bytes(tmp_path, monkeypatch):
    first = tmp_path / "first.xml"
    second = tmp_path / "second.xml"
    for report in (first, second):
        report.write_bytes(XML)
    directory = tmp_path / "ingestion"
    monkeypatch.setattr("sys.argv", [
        "ingestion", "junit", str(first), str(second), str(first),
        "--repository", "owner/repo", "--directory", str(directory),
    ])
    main()
    raw = list((directory / "raw").iterdir())
    assert len(raw) == 1
    assert raw[0].read_bytes() == XML
    normalized = (directory / "normalized" / "junit.jsonl").read_text(encoding="utf-8")
    assert len({json.loads(line)["execution_id"] for line in normalized.splitlines()}) == 8
