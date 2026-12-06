"""Adversarial: ingestion and extraction edge cases (identity, time, errors, size).

Data is MOCK. fixtures/adversarial/MOCK-pytest92-junit.xml is real pytest 9.2.0
output of a synthetic test file. xfail(strict) tests confirm a FINDING.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from xml.etree.ElementTree import ParseError

import pytest

from witness.extraction import (
    LOG_LIMIT,
    MESSAGE_LIMIT,
    Blocked,
    Episode,
    IdentityMapping,
    extract,
    main,
)
from witness.ingestion import junit, test_flare
from witness.ingestion.models import FailureDetails

ROOT = Path(__file__).parents[1]
REAL = ROOT / "fixtures" / "adversarial" / "MOCK-pytest92-junit.xml"
COMMIT = "b46da782a7a051081fd51577749cfc0074db0cc6"
TS = "2026-12-01T10:00:00+00:00"


def read(data: bytes, uri: str = "mock://adversarial.xml", **options):
    return junit.read_report(data, repository="mock/repo", artifact_uri=uri,
                             commit=options.pop("commit", COMMIT), **options)


def one_failure(*, ts: str | None = TS, nodeid: str | None = "tests/t.py::test_x",
                message: str = "assert 1 == 2", body: str = "E   assert 1 == 2") -> bytes:
    stamp = f' timestamp="{ts}"' if ts is not None else ""
    node = f' nodeid="{nodeid}"' if nodeid else ""
    return (f'<testsuite{stamp}><testcase classname="tests.t" name="test_x"{node}>'
            f'<failure message="{message}">{body}\n\ntests/t.py:4: AssertionError'
            "</failure></testcase></testsuite>").encode()


def real_rows():
    return read(REAL.read_bytes(), uri="mock://pytest92.xml")


def mapping_for(row, node: str):
    return {row.test_id: IdentityMapping(identity=row.test_id, node_id=node,
                                         evidence="MOCK reviewed mapping")}


def run_module(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.run([sys.executable, "-m", *args], capture_output=True, text=True,
                          env=env, cwd=ROOT, check=False)


# Risk 2: re-import idempotency ------------------------------------------------

def test_reimport_of_the_same_report_and_uri_gives_identical_episodes():
    first = [extract(r) for r in read(one_failure())]
    again = [extract(r) for r in read(one_failure())]
    assert first == again and isinstance(first[0], Episode)


def test_cli_reimport_from_the_same_path_is_stable_and_deduplicated(tmp_path):
    report = tmp_path / "r.xml"
    report.write_bytes(one_failure())
    ids = []
    for name in ("one", "two"):
        out = tmp_path / name
        ingest = run_module("witness.ingestion", "junit", str(report), str(report),
                            "--repository", "mock/repo", "--commit", COMMIT,
                            "--directory", str(out))
        assert ingest.returncode == 0, ingest.stderr
        assert main([str(out / "normalized" / "junit.jsonl"), "--output", str(out / "x")]) == 0
        lines = (out / "x" / "episodes.jsonl").read_text().splitlines()
        ids.append([json.loads(line)["record"]["failure_id"] for line in lines])
    assert ids[0] == ids[1] and len(ids[0]) == 1


@pytest.mark.xfail(strict=True, reason="FINDING-4: same report bytes at another path -> new "
                   "execution_id and a duplicate episode")
def test_same_report_copied_to_another_path_is_one_episode(tmp_path):
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "r.xml").write_bytes(one_failure())
    ingest = run_module("witness.ingestion", "junit", str(tmp_path / "a" / "r.xml"),
                        str(tmp_path / "b" / "r.xml"), "--repository", "mock/repo",
                        "--commit", COMMIT, "--directory", str(tmp_path / "o"))
    assert ingest.returncode == 0, ingest.stderr
    main([str(tmp_path / "o" / "normalized" / "junit.jsonl"), "--output", str(tmp_path / "x")])
    assert len((tmp_path / "x" / "episodes.jsonl").read_text().splitlines()) == 1  # observed: 2


# Risk 3: chained exceptions, setup and teardown errors -----------------------

def test_real_chained_exception_uses_the_final_exception_and_its_frame():
    row = next(r for r in real_rows() if "test_chained" in r.test_id)
    episode = extract(row, identity_map=mapping_for(row, "tests/test_real.py::test_chained"))
    assert episode.record.error_signature == "RuntimeError: config failed"
    assert [(f.file, f.symbol, f.line) for f in episode.record.stack_frames] == [
        ("tests/test_real.py", "test_chained", 25)]


def test_real_setup_and_teardown_errors_are_unknown_and_blocked():
    rows = real_rows()
    errors = [r for r in rows if r.source_metadata["xml_status"] == "error"]
    assert len(errors) == 2 and {r.outcome for r in errors} == {"UNKNOWN"}
    for row in errors:
        assert "outcome is UNKNOWN, not FAIL" in extract(row).reasons
    # The call failure of the test whose teardown also errored is a separate FAIL row.
    fail = next(r for r in rows if r.outcome == "FAIL" and "teardown" in r.test_id)
    node = "tests/test_real.py::test_fail_then_teardown_error"
    assert extract(fail, identity_map=mapping_for(fail, node)).record.error_signature == (
        "AssertionError: assert 3 == 2")


def test_cli_records_setup_errors_as_blocked(tmp_path, capsys):
    rows = real_rows()
    source = tmp_path / "o.jsonl"
    source.write_text("".join(r.model_dump_json() + "\n" for r in rows), encoding="utf-8")
    main([str(source), "--output", str(tmp_path / "x")])
    blocked = [Blocked.model_validate_json(line) for line in
               (tmp_path / "x" / "blocked.jsonl").read_text(encoding="utf-8").splitlines()]
    errors = {r.execution_id for r in rows if r.source_metadata["xml_status"] == "error"}
    assert sum("outcome is UNKNOWN, not FAIL" in b.reasons for b in blocked) == 2
    assert sorted(b.reasons[1] for b in blocked if b.execution_id in errors) == [
        "setup_error", "teardown_error"]
    episodes = (tmp_path / "x" / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
    assert not any(json.loads(line)["execution_id"] in errors for line in episodes)
    assert json.loads(capsys.readouterr().out)["blocked"] == len(blocked) == 7


@pytest.mark.parametrize(("message", "reason"), [
    ('failed on setup with "RuntimeError: x"', "setup_error"),
    ('failed on teardown with "RuntimeError: x"', "teardown_error"),
    ("collection failure", "collection_error"),
    ("internal error", "internal_error"),
    ("MOCK error from another JUnit producer", "error_phase_unknown"),
    (None, "error_phase_unknown"),
])
def test_junit_error_is_blocked_with_its_phase(message, reason):
    attribute = f' message="{message.replace(chr(34), "&quot;")}"' if message else ""
    data = (f'<testsuite timestamp="{TS}"><testcase classname="tests.t" name="test_x" '
            f'nodeid="tests/t.py::test_x"><error{attribute}>E   RuntimeError: x\n\n'
            "tests/t.py:4: RuntimeError</error></testcase></testsuite>").encode()
    result = extract(read(data)[0])
    assert isinstance(result, Blocked)
    assert result.reasons == ["outcome is UNKNOWN, not FAIL", reason]


def test_cli_never_drops_a_junit_error_and_still_skips_passes(tmp_path):
    data = (f'<testsuite timestamp="{TS}">'
            '<testcase classname="tests.t" name="test_ok" nodeid="tests/t.py::test_ok"/>'
            '<testcase classname="tests.t" name="test_s" nodeid="tests/t.py::test_s">'
            '<skipped message="no"/></testcase>'
            '<testcase classname="tests.t" name="test_c" nodeid="tests/t.py::test_c">'
            '<error message="MOCK error from another producer">boom</error></testcase>'
            "</testsuite>").encode()
    source = tmp_path / "o.jsonl"
    source.write_text("".join(r.model_dump_json() + "\n" for r in read(data)),
                      encoding="utf-8")
    main([str(source), "--output", str(tmp_path / "x")])
    (line,) = (tmp_path / "x" / "blocked.jsonl").read_text(encoding="utf-8").splitlines()
    assert Blocked.model_validate_json(line).reasons[1] == "error_phase_unknown"
    assert (tmp_path / "x" / "episodes.jsonl").read_text(encoding="utf-8") == ""


def test_cli_blocks_an_unrecognized_status_row(tmp_path):
    data = (f'<testsuite timestamp="{TS}"><testcase classname="tests.t" name="test_x" '
            'nodeid="tests/t.py::test_x" status="MOCK-flaky"/></testsuite>').encode()
    rows = read(data)
    assert rows[0].source_metadata["xml_status"] == "unrecognized-status"
    source = tmp_path / "o.jsonl"
    source.write_text(rows[0].model_dump_json() + "\n", encoding="utf-8")
    main([str(source), "--output", str(tmp_path / "x")])
    (line,) = (tmp_path / "x" / "blocked.jsonl").read_text(encoding="utf-8").splitlines()
    assert Blocked.model_validate_json(line).reasons[:2] == [
        "outcome is UNKNOWN, not FAIL", "unrecognized_status"]
    assert (tmp_path / "x" / "episodes.jsonl").read_text(encoding="utf-8") == ""


@pytest.mark.xfail(strict=True, reason="FINDING-10: type from the traceback is joined to a "
                   "message attribute that names another exception")
def test_message_attribute_of_another_exception_is_not_joined_to_the_type():
    body = ("E   FileNotFoundError: missing\n\nsrc/a.py:3: FileNotFoundError\n\n"
            "The above exception was the direct cause of the following exception:\n\n"
            "E   RuntimeError: config failed\n\ntests/t.py:10: RuntimeError")
    data = (f'<testsuite timestamp="{TS}"><testcase classname="tests.t" name="test_x" '
            'nodeid="tests/t.py::test_x"><failure message="FileNotFoundError: missing">'
            f"{body}</failure></testcase></testsuite>").encode()
    signature = extract(read(data)[0]).record.error_signature
    assert signature != "RuntimeError: FileNotFoundError: missing"  # observed: equal


# Risk 4: timestamps ----------------------------------------------------------

@pytest.mark.parametrize(("ts", "reason"), [
    ("2026-12-01T10:00:00", "has no time zone"),
    ("", "no event time"),
    (None, "no event time"),
    ("not-a-date", "unreadable suite timestamp"),
])
def test_missing_or_naive_time_is_blocked_with_a_reason(ts, reason):
    result = extract(read(one_failure(ts=ts))[0])
    assert isinstance(result, Blocked) and any(reason in r for r in result.reasons)


@pytest.mark.parametrize(("ts", "iso"), [
    ("2026-12-01T10:00:00Z", "2026-12-01T10:00:00+00:00"),
    ("2026-12-01T10:00:00+05:30", "2026-12-01T10:00:00+05:30"),
])
def test_aware_time_is_kept_exactly(ts, iso):
    assert extract(read(one_failure(ts=ts))[0]).record.failed_at.isoformat() == iso


def test_outer_testsuites_timestamp_is_not_borrowed():
    data = one_failure(ts=None).replace(b"<testsuite>",
                                        f'<testsuites timestamp="{TS}"><testsuite>'.encode())
    data += b"</testsuites>"
    assert any("no event time" in r for r in extract(read(data)[0]).reasons)


def test_file_mtime_is_never_used_as_event_time(tmp_path):
    report = tmp_path / "r.xml"
    report.write_bytes(one_failure(ts=None))
    os.utime(report, (1_700_000_000, 1_700_000_000))
    ingest = run_module("witness.ingestion", "junit", str(report), "--repository", "mock/repo",
                        "--commit", COMMIT, "--directory", str(tmp_path / "o"))
    assert ingest.returncode == 0, ingest.stderr
    normalized = (tmp_path / "o" / "normalized" / "junit.jsonl").read_text()
    assert json.loads(normalized)["timestamp"] is None
    main([str(tmp_path / "o" / "normalized" / "junit.jsonl"), "--output", str(tmp_path / "x")])
    assert (tmp_path / "x" / "episodes.jsonl").read_text() == ""
    (blocked,) = (tmp_path / "x" / "blocked.jsonl").read_text().splitlines()
    assert "no event time" in blocked and "2023-11-14" not in blocked


def test_test_flare_rows_are_always_blocked_not_given_a_time():
    data = json.dumps([{"run_id": 5, "run_attempt": 1, "created_at": "2026-12-01T10:00:00Z",
                        "pull_request": {"merge_sha": COMMIT},
                        "failed_tests": {"tests/t.py::test_x": {"passes": 1, "failures": 1}}}])
    (row,) = test_flare.read_report(data.encode(), repository="mock/repo",
                                    artifact_uri="mock://flare.json",
                                    verified_attempt_one_logs=True)
    assert extract(row).reasons == [
        "no event time: the source gives neither a test nor a suite timestamp",
        "no exception type or message in the failure details"]


# Risk 5: identity ------------------------------------------------------------

def test_real_parametrized_ids_are_blocked_without_a_mapping():
    params = [r for r in real_rows() if "test_param" in r.test_id]
    assert [json.loads(r.test_id)[2] for r in params] == [
        "test_param[a b]", "test_param[\\xe9\\u2603]", "test_param[a::b]"]
    for row in params:
        assert extract(row).reasons == [
            "JUnit identity has no reviewed mapping to a pytest node ID"]


@pytest.mark.parametrize("param", ["a b", "\\xe9\\u2603", "a::b"])
def test_mapped_parametrized_ids_are_preserved_exactly(param):
    row = next(r for r in real_rows() if json.loads(r.test_id)[2] == f"test_param[{param}]")
    node = f"tests/test_real.py::test_param[{param}]"
    episode = extract(row, identity_map=mapping_for(row, node))
    assert episode.record.test_id == node and episode.identity_source == "verified_mapping"


def test_mapping_to_a_file_is_blocked():
    row = read(one_failure(nodeid=None))[0]
    reasons = extract(row, identity_map=mapping_for(row, "tests/t.py")).reasons
    assert reasons == ["identity 'tests/t.py' does not name a single pytest node"]


@pytest.mark.xfail(strict=True, reason="FINDING-9: '::' inside a parameter id satisfies the "
                   "single-node check")
def test_mapping_without_a_file_part_is_blocked():
    row = read(one_failure(nodeid=None))[0]
    assert isinstance(extract(row, identity_map=mapping_for(row, "test_x[a::b]")), Blocked)


# Risk 7: every reason is kept ------------------------------------------------

def test_blocked_row_keeps_every_reason():
    row = read(one_failure(ts="2026-12-01T10:00:00", nodeid=None), commit=None)[0]
    row = row.model_copy(update={"outcome": "UNKNOWN", "failure_details": None})
    assert extract(row).reasons == [
        "outcome is UNKNOWN, not FAIL",
        "JUnit identity has no reviewed mapping to a pytest node ID",
        "tested commit is unknown",
        "suite timestamp '2026-12-01T10:00:00' has no time zone",
        "no exception type or message in the failure details",
    ]


def test_cli_blocked_row_keeps_every_reason(tmp_path):
    row = read(one_failure(ts="2026-12-01T10:00:00", nodeid=None), commit="abc1234")[0]
    source = tmp_path / "o.jsonl"
    source.write_text(row.model_dump_json() + "\n")
    main([str(source), "--output", str(tmp_path / "x")])
    (line,) = (tmp_path / "x" / "blocked.jsonl").read_text().splitlines()
    assert len(Blocked.model_validate_json(line).reasons) == 3


# Risk 8: size and encoding ---------------------------------------------------

def test_long_log_is_cut_to_the_limit_flagged_and_still_redacted():
    body = "\n".join(f"E   line {i} token=ghp_{'a' * 36}" for i in range(500))
    episode = extract(read(one_failure(body="E   assert 1 == 2\n" + body))[0])
    assert episode.log_truncated is True and len(episode.record.log_redacted) == LOG_LIMIT
    assert "ghp_" not in episode.record.log_redacted
    assert episode.record.error_signature == "AssertionError: assert 1 == 2"


def test_short_log_is_not_flagged():
    assert extract(read(one_failure())[0]).log_truncated is False


@pytest.mark.xfail(strict=True, reason="FINDING-8: truncation can start inside a redaction "
                   "marker")
def test_truncated_log_does_not_start_inside_a_marker():
    body = "\n".join(f"E   line {i} token=ghp_{'a' * 36}" for i in range(500))
    log = extract(read(one_failure(body=body))[0]).record.log_redacted
    assert not log.startswith("ted:secret>")  # observed: it does


def test_long_message_is_cut_and_keeps_its_leading_values():
    record = extract(read(one_failure(message=f"assert {'9' * 700} == 2"))[0]).record
    assert record.error_signature == "AssertionError: " + f"assert {'9' * 700} == 2"[
        :MESSAGE_LIMIT]


def test_invalid_utf8_bytes_are_rejected_not_guessed(tmp_path):
    data = one_failure().replace(b"assert 1 == 2\"", b"assert \xff == 2\"")
    data = b'<?xml version="1.0" encoding="utf-8"?>' + data
    with pytest.raises(ParseError):
        read(data)
    report = tmp_path / "bad.xml"
    report.write_bytes(data)
    ingest = run_module("witness.ingestion", "junit", str(report), "--repository", "mock/repo",
                        "--directory", str(tmp_path / "o"))
    assert ingest.returncode == 1 and "invalid report bad.xml" in ingest.stderr
    assert not (tmp_path / "o").exists()


def test_declared_latin1_is_decoded():
    data = (b'<?xml version="1.0" encoding="latin-1"?>'
            + one_failure(message="caf\xe9 != cafe", body="E   caf\xe9 != cafe"
                          ).replace("\xe9".encode(), b"\xe9"))
    row = read(data)[0]
    assert row.failure_details.message == "café != cafe"


def test_details_object_is_never_shared_between_rows():
    rows = read(one_failure()) + read(one_failure(), uri="mock://other.xml")
    assert rows[0].failure_details == rows[1].failure_details == FailureDetails(
        message="assert 1 == 2", traceback="E   assert 1 == 2\n\ntests/t.py:4: AssertionError")
    assert rows[0].execution_id != rows[1].execution_id
