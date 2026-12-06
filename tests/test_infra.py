"""The infrastructure rule: false positives are the costly error.

All records here are MOCK (fixtures/infra/failure_records.jsonl) except the
real freezegun C001 episode.
"""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from witness.infra import (
    MIN_UNRELATED,
    RULE_VERSION,
    WINDOW,
    Concurrent,
    concurrent_from_record,
    infra_evidence,
)
from witness.rules import load_rules
from witness.schemas import FailureRecord
from witness.verdict import verdict

ROOT = Path(__file__).parents[1]
RECORDS = {
    row["failure_id"]: FailureRecord.model_validate_json(json.dumps(row))
    for row in map(json.loads, (ROOT / "fixtures/infra/failure_records.jsonl")
                   .read_text(encoding="utf-8").splitlines())
}
DNS = RECORDS["MOCK-infra-dns"]
DNS_SIGNATURE = ("requests.exceptions.ConnectionError: HTTPSConnectionPool(host='pypi.org', "
                 "port=443): Max retries exceeded (Caused by NameResolutionError(\"Failed to "
                 "resolve 'pypi.org' ([Errno -3] Temporary failure in name resolution)\"))")


def neighbour(n, test_id=None, minutes=1, repo=None, signature=DNS_SIGNATURE):
    return Concurrent(
        failure_id=f"MOCK-n{n}", repo=repo or DNS.repo,
        test_id=test_id or f"tests/test_other_{n}.py::test_{n}",
        failed_at=DNS.failed_at + timedelta(minutes=minutes), error_signature=signature,
    )


def test_constants_are_explicit_and_versioned():
    assert RULE_VERSION == "infra-v1"
    assert MIN_UNRELATED == 3 and WINDOW == timedelta(minutes=15)


def test_real_freezegun_c001_episode_gives_no_signal():
    line = (ROOT / "fixtures/person_b/freezegun-C001-episode.jsonl").read_text(
        encoding="utf-8").splitlines()[0]
    record = FailureRecord.model_validate_json(json.dumps(json.loads(line)["record"]))
    found = infra_evidence(record)
    assert not found.signal and found.matched_patterns == []
    assert found.rule_version == RULE_VERSION


def test_isolated_timeout_gives_no_signal_even_with_concurrent_timeouts():
    record = RECORDS["MOCK-infra-timeout"]
    others = [neighbour(n, signature="TimeoutError: took too long") for n in range(5)]
    found = infra_evidence(record, others)
    assert not found.signal and found.matched_patterns == []


def test_dns_failure_alone_gives_no_signal():
    found = infra_evidence(DNS)
    assert not found.signal
    assert "weak.dns.temporary_failure" in found.matched_patterns
    assert "only 0 unrelated" in found.reasons[0]


def test_dns_failure_with_three_unrelated_concurrent_dns_failures_gives_signal():
    others = [neighbour(1, minutes=-10), neighbour(2), neighbour(3, minutes=15)]
    found = infra_evidence(DNS, others)
    assert found.signal
    assert found.corroborating_ids == ["MOCK-n1", "MOCK-n2", "MOCK-n3"]
    assert "dns signature corroborated by 3 unrelated test(s)" in found.reasons[0]


def test_two_unrelated_is_not_enough():
    assert not infra_evidence(DNS, [neighbour(1), neighbour(2)]).signal


def test_failures_of_the_same_test_do_not_corroborate():
    same = [neighbour(n, test_id=DNS.test_id) for n in range(3)]
    params = [neighbour(n, test_id=f"{DNS.test_id}[{n}]") for n in range(3, 6)]
    myself = Concurrent(DNS.failure_id, DNS.repo, "tests/x.py::y", DNS.failed_at,
                        DNS_SIGNATURE)
    found = infra_evidence(DNS, [*same, *params, myself, myself])
    assert not found.signal and found.corroborating_ids == []


def test_failures_outside_window_or_in_another_repo_do_not_corroborate():
    late = [neighbour(n, minutes=16) for n in range(3)]
    early = [neighbour(n, minutes=-16) for n in range(3, 6)]
    elsewhere = [neighbour(n, repo="mock-owner/other-repo") for n in range(6, 9)]
    assert not infra_evidence(DNS, [*late, *early, *elsewhere]).signal


def test_concurrent_failures_of_another_class_do_not_corroborate():
    others = [neighbour(n, signature="AssertionError: Temporary failure in name resolution")
              for n in range(3)]
    others += [neighbour(n, signature="ConnectionRefusedError: [Errno 111] Connection refused")
               for n in range(3, 6)]
    assert not infra_evidence(DNS, others).signal


def test_naive_concurrent_timestamps_are_ignored_not_guessed():
    when = datetime(2026, 12, 1, 10)  # noqa: DTZ001 - naive on purpose
    naive = [Concurrent(f"MOCK-z{n}", DNS.repo, f"tests/z{n}.py::t", when, DNS_SIGNATURE)
             for n in range(3)]
    found = infra_evidence(DNS, naive)
    assert not found.signal and "no time zone" in found.reasons[0]


@pytest.mark.parametrize("failure_id, pattern", [
    ("MOCK-infra-runner-lost", "strong.runner_lost.github"),
    ("MOCK-infra-disk-full", "strong.disk_full.enospc"),
])
def test_strong_runner_signature_alone_gives_signal(failure_id, pattern):
    found = infra_evidence(RECORDS[failure_id])
    assert found.signal and pattern in found.matched_patterns
    assert found.corroborating_ids == []


def test_mocked_connection_error_in_test_code_is_application_failure():
    """Documented behaviour: a mock marker in the log vetoes every match, even
    with corroboration, because the test can print the text itself."""
    record = RECORDS["MOCK-infra-mocked-connection"]
    found = infra_evidence(record, [neighbour(n) for n in range(5)])
    assert not found.signal
    assert "weak.dns.unknown_name" in found.matched_patterns
    assert "'mocker'" in found.reasons[0]


def test_refused_localhost_port_is_not_infra():
    found = infra_evidence(RECORDS["MOCK-infra-local-refused"], [neighbour(n) for n in range(5)])
    assert not found.signal and found.matched_patterns == []


@pytest.mark.parametrize("text", [
    "[MOCK] E   AssertionError: assert 'No space left on device' in msg",
    "[MOCK]\n    raise OSError(28, 'No space left on device')  # [Errno 28] No space left on device",
    "[MOCK] E   RuntimeError: connection error, timeout",
])
def test_assertions_source_lines_and_broad_words_do_not_match(text):
    record = DNS.model_copy(update={"log_redacted": text, "error_type": "AssertionError",
                                    "error_signature": "AssertionError: x"})
    found = infra_evidence(record, [neighbour(n) for n in range(5)])
    assert not found.signal and found.matched_patterns == []


def test_concurrent_from_record_round_trip():
    others = [concurrent_from_record(DNS.model_copy(update={
        "failure_id": f"MOCK-c{n}", "test_id": f"tests/c{n}.py::t"})) for n in range(3)]
    assert infra_evidence(DNS, [concurrent_from_record(DNS), *others]).signal


def test_signal_reaches_verdict_engine_as_infra_with_zero_reruns():
    found = infra_evidence(DNS, [neighbour(n) for n in range(3)])
    record = DNS.model_copy(update={"infra_signal": found.signal})
    answer = verdict(record, [], load_rules(ROOT / "rules.yaml"))
    assert answer.verdict == "infra" and answer.action == "escalate"
    assert answer.evidence == [] and answer.pass_count == 0 and answer.fail_count == 0


def test_mock_person_b_infra_fixture_would_not_pass_this_rule():
    """fixtures/mock_person_b hand-sets infra_signal on 'registry unreachable'.
    That text names no host and no DNS/TLS/5xx detail, so infra-v1 says no."""
    rows = (ROOT / "fixtures/mock_person_b/failure_records.jsonl").read_text(
        encoding="utf-8").splitlines()
    row = next(json.loads(r) for r in rows if json.loads(r)["failure_id"] == "MOCK-infra")
    record = FailureRecord.model_validate_json(json.dumps(row))
    assert record.infra_signal and not infra_evidence(record).signal
