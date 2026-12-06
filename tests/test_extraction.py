"""Person B: a failed observation becomes a FailureRecord that A's code accepts."""

import json
from pathlib import Path

import pytest

from witness.extraction import (
    Blocked, Episode, IdentityMapping, episode_id, extract, main, parse_exception, parse_frames,
)
from witness.ingestion import junit
from witness.ingestion.models import FailureDetails
from witness.ingestion.models import TestExecutionRecord as ExecutionRecord
from witness.redaction import redact
from witness.schemas import FailureRecord, FailureSignature, StackFrame
from witness.signature import Frame, Signature, compare, from_record

FIXTURES = Path(__file__).parent.parent / "fixtures" / "person_b"
CAPTURE = FIXTURES / "freezegun-C001-trigger.redacted.xml"
COMMIT = "b46da782a7a051081fd51577749cfc0074db0cc6"
NODE = "tests/test_class_import.py::test_import_after_start"
TRIGGER = json.dumps([None, "tests.test_class_import", "test_import_after_start[2-2]"])
MAPPING = {TRIGGER: IdentityMapping(
    identity=TRIGGER, node_id=NODE,
    evidence="pytest-repeat session suffix [2-2] is the second same-process execution",
)}


def capture(**context) -> list[ExecutionRecord]:
    options = dict(repository="spulec/freezegun", commit=COMMIT, run_id="C001-fresh-b-trigger",
                   attempt=1, artifact_uri="witness-private://C001-fresh-b/trigger.xml")
    return junit.read_report(CAPTURE.read_bytes(), **(options | context))


def failed(**context) -> ExecutionRecord:
    return next(row for row in capture(**context) if row.outcome == "FAIL")


def probe_signature() -> Signature:
    found = FailureSignature.model_validate_json(
        (FIXTURES / "freezegun-C001-probe-signature.json").read_bytes())
    return Signature(found.error_type, found.message,
                     tuple(Frame(f.file, f.symbol, f.line) for f in found.frames))


def test_real_capture_becomes_a_valid_failure_record():
    episode = extract(failed(), identity_map=MAPPING)
    assert isinstance(episode, Episode)
    record = episode.record
    assert FailureRecord.model_validate_json(record.model_dump_json()) == record
    assert record.repo == "spulec/freezegun" and record.commit == COMMIT
    assert record.test_id == NODE
    assert record.failed_at.isoformat() == "2026-12-05T03:05:15.639192+05:30"
    assert episode.failed_at_source == "testsuite_start"
    assert record.error_type == "AssertionError"
    assert record.error_signature.startswith(
        "AssertionError: assert 'tests.another_module' not in dict_keys(['sys',")
    assert [f.model_dump() for f in record.stack_frames] == [
        {"file": "tests/test_class_import.py", "symbol": "test_import_after_start", "line": 135}]
    assert record.last_green_commit is None and record.infra_signal is False
    assert record.decide is record.cluster_id is record.category_guess is None
    assert episode.identity_source == "verified_mapping"
    assert episode.reported_identity == TRIGGER


def test_record_matches_the_probe_signature_of_the_same_real_failure():
    record = extract(failed(), identity_map=MAPPING).record
    assert compare(from_record(record), probe_signature()) == "match"
    without_frames = record.model_copy(update={"stack_frames": []})
    assert compare(from_record(without_frames), probe_signature()) == "message_match"


def test_reimport_gives_the_same_episode():
    first = extract(failed(), identity_map=MAPPING)
    again = extract(failed(), identity_map=MAPPING)
    assert first == again
    assert first.record.failure_id == episode_id(first.execution_id)
    other_run = extract(failed(run_id="another-run"), identity_map=MAPPING)
    assert other_run.record.failure_id != first.record.failure_id


def test_junit_identity_without_a_reviewed_mapping_is_blocked():
    blocked = extract(failed())
    assert isinstance(blocked, Blocked)
    assert blocked.reasons == ["JUnit identity has no reviewed mapping to a pytest node ID"]
    assert blocked.reported_identity == TRIGGER


def test_every_blocking_reason_is_kept():
    row = failed(commit=None)
    row = row.model_copy(update={"source_metadata": row.source_metadata | {
        "testsuite_timestamp": "2026-12-05T03:05:15"}})
    blocked = extract(row)
    assert isinstance(blocked, Blocked)
    assert blocked.reasons == [
        "JUnit identity has no reviewed mapping to a pytest node ID",
        "tested commit is unknown",
        "suite timestamp '2026-12-05T03:05:15' has no time zone",
    ]


@pytest.mark.parametrize(("change", "reason"), [
    ({"commit": "b46da78"}, "is not a full 40-character SHA"),
    ({"source_metadata": {}}, "no event time"),
    ({"outcome": "UNKNOWN"}, "outcome is UNKNOWN, not FAIL"),
    ({"failure_details": None}, "no exception type or message"),
])
def test_incomplete_observations_are_blocked(change, reason):
    blocked = extract(failed().model_copy(update=change), identity_map=MAPPING)
    assert isinstance(blocked, Blocked)
    assert any(reason in text for text in blocked.reasons)


def test_setup_errors_are_not_promoted():
    xml = (b'<testsuite timestamp="2026-12-01T10:00:00+00:00"><testcase classname="t" name="x">'
           b'<error message="fixture broke">trace</error></testcase></testsuite>')
    (row,) = junit.read_report(xml, repository="o/r", artifact_uri="r.xml", commit=COMMIT)
    assert row.outcome == "UNKNOWN"
    assert "outcome is UNKNOWN, not FAIL" in extract(row).reasons


def with_details(row: ExecutionRecord, message: str, traceback: str, **changes):
    details = FailureDetails(message=message, traceback=traceback)
    return row.model_copy(update={"failure_details": details, **changes})


def price_failure(actual: int) -> ExecutionRecord:
    traceback = (f"def test_total(case):\n>       assert total(case) == 100\n"
                 f"E       assert {actual} == 100\n\ntests/test_price.py:12: AssertionError")
    return with_details(failed(), f"assert {actual} == 100", traceback,
                        test_id="tests/test_price.py::test_total[eur-2]",
                        identity_kind="pytest_node_id")


def test_pytest_node_ids_need_no_mapping_and_numbers_are_kept():
    record = extract(price_failure(110)).record
    assert record.test_id == "tests/test_price.py::test_total[eur-2]"
    assert record.error_signature == "AssertionError: assert 110 == 100"
    other = extract(price_failure(120)).record
    assert other.error_signature == "AssertionError: assert 120 == 100"
    assert other.stack_frames == record.stack_frames == [
        StackFrame(file="tests/test_price.py", symbol="test_total", line=12)]


def test_different_errors_do_not_match_in_a_s_matcher():
    record = extract(failed(), identity_map=MAPPING).record
    key_error = Signature("KeyError", "'name'", probe_signature().frames)
    assert compare(from_record(record), key_error) == "different"


LONG = """\
def test_checkout(client):
>       pay(client, 3)

tests/test_shop.py:20:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

client = <Client>

    @retry(times=2)
    def pay(client, amount):
>       client.charge(amount)

src/shop/pay.py:41:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

>   raise Timeout()

.venv/Lib/site-packages/requests/api.py:9:
_ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _ _

>   CHARGES.append(amount)
E   ValueError: charged twice: 2 charges for order 17

src\\shop\\ledger.py:7: ValueError"""


def test_long_style_frames_outermost_first_with_unverifiable_frames_omitted():
    frames, omitted = parse_frames(LONG)
    assert [(f.file, f.symbol, f.line) for f in frames] == [
        ("tests/test_shop.py", "test_checkout", 20), ("src/shop/pay.py", "pay", 41)]
    assert omitted == 1  # ledger.py has no def line in its excerpt
    assert parse_exception(None, LONG, None) == (
        "ValueError", "charged twice: 2 charges for order 17")


def test_short_native_and_chained_tracebacks():
    short = ("tests/test_a.py:5: in test_a\n    helper()\n"
             "src/a.py:9: in helper\n    raise KeyError('x')\nE   KeyError: 'x'")
    frames, _ = parse_frames(short)
    assert [(f.file, f.symbol, f.line) for f in frames] == [
        ("tests/test_a.py", "test_a", 5), ("src/a.py", "helper", 9)]
    native = ('Traceback (most recent call last):\n'
              '  File "C:\\\\work\\\\repo\\\\src\\\\b.py", line 3, in load\n'
              '    open(p)\n'
              'FileNotFoundError: missing.cfg\n\n'
              'The above exception was the direct cause of the following exception:\n\n'
              'Traceback (most recent call last):\n'
              '  File "C:\\\\work\\\\repo\\\\tests\\\\test_b.py", line 8, in test_b\n'
              '    load()\n'
              '  File "/usr/lib/python3.11/json/__init__.py", line 2, in loads\n'
              'RuntimeError: config failed')
    frames, _ = parse_frames(native.replace("\\\\", "\\").replace("C:\\work\\repo", "<repo>"))
    assert [(f.file, f.symbol, f.line) for f in frames] == [("tests/test_b.py", "test_b", 8)]
    assert parse_exception(None, native, None) == ("RuntimeError", "config failed")


def test_redaction_removes_secrets_and_personal_paths_but_keeps_values():
    text = ("token=ghp_abcdefghijklmnopqrstuvwxyz0123456789 password: hunter2 "
            "https://bot:s3cret@registry.example.com/x Authorization: Bearer abc.def "
            "C:\\\\Users\\\\Jane Doe\\\\AppData\\\\x.py /home/jane/.cache/y.py "
            "mail jane@example.com assert token == 'abc' and 3 == 4 at D:\\ci\\job\\run.py")
    result = redact(text)
    for secret in ("ghp_", "hunter2", "s3cret", "Jane Doe", "/home/jane", "jane@", "abc.def",
                   "D:\\ci"):
        assert secret not in result.text
    assert "assert token == 'abc' and 3 == 4" in result.text
    assert "<home>" in result.text and "<path>/run.py" in result.text
    assert set(result.counts) >= {"token", "assignment", "url_credentials", "auth_header",
                                  "home_path", "email", "absolute_path"}


def test_nested_credentials_in_failure_text_are_redacted():
    row = with_details(
        failed(), "AssertionError: assert {'env': {'API_KEY=sk_live_42'}} == {}",
        "E   AssertionError: assert {'env': {'API_KEY=sk_live_42'}} == {}\n\n"
        "tests/test_class_import.py:135: AssertionError")
    episode = extract(row, identity_map=MAPPING)
    assert "sk_live_42" not in episode.record.model_dump_json()
    assert episode.redactions["assignment"] == 2


def test_cli_writes_episodes_and_blocked_rows(tmp_path):
    source = tmp_path / "junit.jsonl"
    source.write_text("".join(r.model_dump_json() + "\n" for r in capture()), encoding="utf-8")
    mapping = tmp_path / "map.json"
    mapping.write_text(json.dumps([MAPPING[TRIGGER].model_dump()]), encoding="utf-8")
    assert main([str(source), "--output", str(tmp_path / "a"), "--identity-map", str(mapping)]) == 0
    assert main([str(source), "--output", str(tmp_path / "b")]) == 0
    episodes = (tmp_path / "a" / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(episodes) == 1 and Episode.model_validate_json(episodes[0]).record.test_id == NODE
    blocked = (tmp_path / "b" / "blocked.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(blocked) == 1 and (tmp_path / "b" / "episodes.jsonl").read_text() == ""
