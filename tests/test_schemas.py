from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from witness.schemas import FailureRecord, RunResult, Verdict

FIXTURES = Path(__file__).parents[1] / "fixtures"


def load(path, model):
    lines = path.read_text(encoding="utf-8").splitlines()
    return [model.model_validate_json(line) for line in lines]


def failure(**changes):
    data = dict(
        failure_id="f1", repo="owner/name", commit="abc123",
        failed_at=datetime(2026, 12, 1, tzinfo=UTC),
        test_id="tests/test_a.py::test_x", error_signature="AssertionError",
        log_redacted="", infra_signal=False,
    )
    return FailureRecord(**(data | changes))


def run(**changes):
    data = dict(
        run_id="r1", failure_id="f1", commit="abc123",
        test_id="tests/test_a.py::test_x", axis="repeat", attempt=1,
        outcome="passed", exit_status=0, duration_s=0.1, output_tail="",
    )
    return RunResult(**(data | changes))


def verdict(**changes):
    data = dict(
        failure_id="f1", verdict="flake", evidence=["r1", "r2", "r3"],
        pass_count=1, fail_count=2,
        action="quarantine_pr",
    )
    return Verdict(**(data | changes))


def test_failure_example_from_the_plan_is_accepted():
    failure(
        failure_id="run-8812-test_cache_expiry", last_green_commit="9f0e11",
        stack_frames=[{"file": "src/cache.py", "symbol": "Cache.evict", "line": 88}],
        cluster_id=14, similar_past=["run-7710-x"], category_guess="order_dependent",
        category_conf=0.71, decide="needs_reruns", decide_conf=0.64,
    )


def test_failure_works_when_every_model_is_down():
    assert failure().decide is None


@pytest.mark.parametrize("field", ["commit", "test_id", "failure_id", "infra_signal"])
def test_failure_identity_fields_are_required(field):
    data = failure().model_dump()
    del data[field]
    with pytest.raises(ValidationError, match=field):
        FailureRecord(**data)


@pytest.mark.parametrize("changes", [
    {"categry_guess": "typo"},          # unknown field
    {"category_conf": 1.5},             # not a probability
    {"category_conf": float("nan")},
    {"infra_signal": "false"},          # text, not a boolean
    {"commit": "--force"},              # would look like a git option
    {"commit": "abc123\n"},
    {"test_id": "--collect-only"},      # would look like a pytest option
    {"test_id": "tests/a.py::t\n-x"},
    {"repo": "../elsewhere"},
    {"failed_at": datetime(2026, 12, 1)},  # no time zone: history cutoff unclear
    {"stack_frames": [{"file": "/abs/src/a.py", "symbol": "f", "line": 1}]},
    {"stack_frames": [{"file": "C:/src/a.py", "symbol": "f", "line": 1}]},
    {"stack_frames": [{"file": r"src\a.py", "symbol": "f", "line": 1}]},
    {"stack_frames": [{"file": "../other/a.py", "symbol": "f", "line": 1}]},
    {"label": "flake"},                 # checked labels never travel with a failure
])
def test_bad_failure_is_rejected(changes):
    with pytest.raises(ValidationError):
        failure(**changes)


@pytest.mark.parametrize("outcome,exit_status", [
    ("passed", 0), ("passed", 1), ("failed", 1), ("skipped", 0),
    ("error", 4), ("error", None), ("timeout", None),
])
def test_valid_outcomes(outcome, exit_status):
    run(outcome=outcome, exit_status=exit_status)


@pytest.mark.parametrize("changes", [
    {"outcome": "failed", "exit_status": 0},
    {"outcome": "passed", "exit_status": None},
    {"outcome": "timeout", "exit_status": 1},
    {"outcome": "flaky"},
    {"axis": "moon_phase"},
    {"attempt": 0},
    {"workers": 0},
    {"workers": True},
    {"duration_s": -1.0},
    {"duration_s": float("inf")},
])
def test_bad_run_is_rejected(changes):
    with pytest.raises(ValidationError):
        run(**changes)


def test_failure_signature_only_on_failed_runs():
    signature = {"error_type": "AssertionError", "message": "",
                 "frames": [{"file": "tests/test_a.py", "symbol": "test_x", "line": 3}]}
    assert run(outcome="failed", exit_status=1, failure_signature=signature)
    assert run(outcome="failed", exit_status=1).failure_signature is None  # can't tell
    with pytest.raises(ValidationError):
        run(outcome="passed", exit_status=0, failure_signature=signature)


def test_fields_cannot_be_reassigned():
    result = run()
    with pytest.raises(ValidationError):
        result.outcome = "failed"


def test_json_round_trip_loses_nothing():
    original = run(env={"TZ": "UTC"}, seed=7, order=["tests/test_a.py::test_x"])
    assert RunResult.model_validate_json(original.model_dump_json()) == original


def test_valid_verdicts():
    verdict()
    verdict(verdict="regression", action="attribute", pass_count=0)
    verdict(verdict="infra", action="escalate", evidence=[], fail_count=0)
    verdict(verdict="unknown", action="escalate", missing_evidence="no failure seen")


@pytest.mark.parametrize("changes", [
    {"evidence": []},                                        # unproven flake
    {"fail_count": 1},                                       # needs 2 failures
    {"pass_count": 0},                                       # never passed
    {"verdict": "regression"},                               # quarantining a bug
    {"verdict": "unknown", "missing_evidence": "x"},         # quarantining unknown
    {"verdict": "unknown", "action": "escalate"},            # no reason given
    {"verdict": "infra"},
])
def test_unsafe_verdict_is_rejected(changes):
    with pytest.raises(ValidationError):
        verdict(**changes)


def test_mock_failure_records():
    rows = load(FIXTURES / "mock_person_b" / "failure_records.jsonl", FailureRecord)
    assert len(rows) == 5
    assert all(r.failure_id.startswith("MOCK-") for r in rows)


def test_mock_run_results_link_to_failures():
    rows = load(FIXTURES / "run_results.jsonl", RunResult)
    failures = {
        f.failure_id: f
        for f in load(FIXTURES / "mock_person_b" / "failure_records.jsonl", FailureRecord)
    }
    assert len(rows) == 20
    assert len({r.run_id for r in rows}) == 20
    assert all("[MOCK]" in r.output_tail for r in rows)
    for r in rows:
        assert (r.commit, r.test_id) == (
            failures[r.failure_id].commit, failures[r.failure_id].test_id
        )
    attempts = Counter((r.failure_id, r.axis, r.attempt) for r in rows)
    assert max(attempts.values()) == 1
