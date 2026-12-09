"""Risk: a wrong verdict, above all quarantining something that is not a flake."""

import re
from pathlib import Path

import pytest

from conftest import GREEN, RED, mock_record, mock_run
from witness.harness.axes import environment, isolation, repeat, shuffled
from witness.schemas import FailureSignature
from witness.verdict import verdict

WITNESS = Path(__file__).parents[1] / "witness"


def runs(*specs):
    """specs: (outcome, setting) or (outcome, setting, commit). Ids r1, r2..."""
    made = []
    for n, spec in enumerate(specs, start=1):
        outcome, setting, *commit = spec
        same_setting = sum(1 for m in made if m.axis == setting.axis and
                           m.commit == (commit[0] if commit else RED))
        made.append(mock_run(f"r{n}", outcome, setting, same_setting + 1,
                             commit[0] if commit else RED))
    return made


def judge(rules, results, **record_changes):
    return verdict(mock_record(**record_changes), results, rules)


ALONE, FILE = repeat(), isolation()
REGRESSION = runs(*[("failed", ALONE)] * 6, *[("passed", ALONE, GREEN)] * 4,
                  *[("failed", FILE)] * 2)
BEFORE = ("failed", ALONE, GREEN)  # the same failure on the last good commit


def test_infra_comes_only_from_infra_signal(rules):
    flaky = runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE), BEFORE)
    assert judge(rules, flaky, infra_signal=True).verdict == "infra"
    assert judge(rules, flaky).verdict == "flake"  # not infra without the signal
    assert judge(rules, [], infra_signal=True).verdict == "infra"


def test_person_b_scenario_different_error_is_never_a_flake(rules):
    """History says flaky; the reruns fail with a different error."""
    results = runs(("passed", ALONE), ("passed", ALONE),
                   ("different", ALONE), ("different", ALONE), ("different", ALONE))
    with_history = dict(similar_past=["MOCK-past-flake-1", "MOCK-past-flake-2"],
                        category_guess="flaky_timing", category_conf=0.93)
    for changes in ({}, with_history):  # history must not change the answer
        result = judge(rules, results, **changes)
        assert (result.verdict, result.action) == ("unknown", "escalate")
        assert result.fail_count == 0  # different failures never count
        assert "ConnectionError at src/client.py:40" in result.missing_evidence


def test_a_different_error_blocks_an_otherwise_proven_flake(rules):
    results = runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE),
                   ("different", ALONE))
    assert judge(rules, results).verdict == "unknown"


def test_flake_proof_a(rules):
    results = runs(("passed", ALONE), ("failed", ALONE), ("skipped", ALONE),
                   ("failed", ALONE), BEFORE)
    result = judge(rules, results)
    assert (result.verdict, result.action) == ("flake", "quarantine_pr")
    assert (result.pass_count, result.fail_count) == (1, 2)  # failing commit only
    assert set(result.evidence) == {"r1", "r2", "r4", "r5"}  # the skip is not evidence


@pytest.mark.parametrize("green,missing", [
    # Person C's E102: a new product bug that fails only sometimes.
    ([("passed", ALONE, GREEN)] * 6, "never failed this way in 6 run(s)"),
    ([], "not run on the last good commit"),
    # Failing differently on the last good commit proves nothing.
    ([("different", ALONE, GREEN)], "does not pass on the last good commit"),
])
def test_flake_must_have_failed_before_the_change(rules, green, missing):
    results = runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE), *green)
    result = judge(rules, results)
    assert (result.verdict, result.action) == ("unknown", "escalate")
    assert missing in result.missing_evidence


def test_no_last_good_commit_means_no_flake(rules):
    results = runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE))
    result = judge(rules, results, last_green_commit=None)
    assert result.verdict == "unknown"
    assert "no last good commit" in result.missing_evidence


def test_changed_assertion_values_never_give_a_quarantine(rules):
    """Person B's FINDING-1: 'assert 3 == 2' originally, 'assert 7 == 2' now."""
    seven = FailureSignature.model_validate(
        {"error_type": "AssertionError", "message": "assert 7 == 2",
         "frames": [{"file": "t.py", "symbol": "test_x", "line": 10}]})
    results = [r.model_copy(update={"failure_signature": seven}) if r.outcome == "failed"
               else r for r in runs(("passed", ALONE), ("failed", ALONE),
                                    ("failed", ALONE), BEFORE)]
    result = judge(rules, results, error_signature="AssertionError: assert 3 == 2")
    assert (result.verdict, result.fail_count) == ("unknown", 0)


def test_flake_proof_b_needs_one_exact_setting(rules):
    seed2, seed5 = shuffled(2), shuffled(5)
    same = runs(("passed", ALONE), ("failed", seed2), ("failed", seed2),
                ("failed", seed2, GREEN))
    assert judge(rules, same).verdict == "flake"
    different_seeds = runs(("passed", ALONE), ("failed", seed2), ("failed", seed5))
    result = judge(rules, different_seeds)
    assert result.verdict == "unknown"
    assert "one exact setting" in result.missing_evidence
    # A failure alone with no details blocks proof B, and can't give proof A.
    fails_alone_too = runs(("passed", ALONE), ("failed", ALONE),
                           ("failed", seed2), ("failed", seed2))
    fails_alone_too[1] = fails_alone_too[1].model_copy(update={"failure_signature": None})
    assert judge(rules, fails_alone_too).verdict == "unknown"


def test_timezone_only_failures_are_not_a_flake(rules):
    new_york = environment("America/New_York")
    results = runs(("passed", ALONE), ("failed", new_york), ("failed", new_york))
    result = judge(rules, results)
    assert result.verdict == "unknown"
    assert "time zone" in result.missing_evidence


@pytest.mark.parametrize("specs,missing", [
    ([("passed", ALONE)] * 3, "not reproduced"),
    ([("passed", ALONE), ("failed", ALONE)], "only 1 matching failure"),
    # Failures with no details can't be compared, so they count for nothing.
    ([("passed", ALONE), ("cant_tell", ALONE), ("cant_tell", ALONE)], "not reproduced"),
    ([("failed", ALONE), ("skipped", ALONE), ("error", ALONE), ("timeout", ALONE)],
     "only 1 matching failure"),
])
def test_unknown_names_what_is_missing(rules, specs, missing):
    results = []
    for n, (outcome, setting) in enumerate(specs, start=1):
        run = mock_run(f"r{n}", "failed" if outcome == "cant_tell" else outcome,
                       setting, attempt=n)
        if outcome == "cant_tell":
            run = run.model_copy(update={"failure_signature": None})
        results.append(run)
    result = judge(rules, results)
    assert result.verdict == "unknown"
    assert missing in result.missing_evidence


def test_same_type_in_a_different_place_does_not_match(rules):
    elsewhere = FailureSignature.model_validate(
        {"error_type": "AssertionError", "message": "expected 3 got 2",
         "frames": [{"file": "t.py", "symbol": "test_x", "line": 99}]})
    results = [r.model_copy(update={"failure_signature": elsewhere}) if r.outcome == "failed"
               else r for r in runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE))]
    assert judge(rules, results).verdict == "unknown"


def test_regression(rules):
    result = judge(rules, REGRESSION)
    assert (result.verdict, result.action) == ("regression", "attribute")
    assert (result.pass_count, result.fail_count) == (0, 8)


@pytest.mark.parametrize("change,missing", [
    (lambda rs: [r for r in rs if r.commit != GREEN], "not run on the last good commit"),
    (lambda rs: [r.model_copy(update={"outcome": "failed", "exit_status": 1})
                 if r.run_id == "r7" else r for r in rs], "last good commit"),
    (lambda rs: rs[:-1], "not yet on every required kind of run"),
    # An extra failing run on the good commit, beyond the 4 passes.
    (lambda rs: rs + runs(*[("passed", ALONE)] * 12, ("failed", ALONE, GREEN))[-1:],
     "last good commit"),
    # Passed once on the failing commit, so it does not fail every time; with
    # the last good commit always passing it may be a new intermittent bug.
    (lambda rs: rs + [mock_run("extra", "passed", shuffled(1))], "new intermittent bug"),
])
def test_regression_needs_every_part_of_the_proof(rules, change, missing):
    result = judge(rules, change(REGRESSION))
    assert result.verdict == "unknown"
    assert missing in result.missing_evidence


def test_setup_type_errors_never_prove_a_regression(rules):
    result = judge(rules, REGRESSION, error_type="FileNotFoundError",
                   error_signature="FileNotFoundError: config.json")
    assert result.verdict == "unknown"  # the rerun type differs from the record...
    # ...and even with matching reruns, the error type itself rules it out.
    missing_file = FailureSignature.model_validate(
        {"error_type": "FileNotFoundError", "message": "config.json",
         "frames": [{"file": "t.py", "symbol": "test_x", "line": 10}]})
    same = [r.model_copy(update={"failure_signature": missing_file})
            if r.outcome == "failed" else r for r in REGRESSION]
    result = judge(rules, same, error_type="FileNotFoundError",
                   error_signature="FileNotFoundError: config.json")
    assert result.verdict == "unknown"


def test_no_last_good_commit_means_no_regression(rules):
    red_only = [r for r in REGRESSION if r.commit == RED]
    result = judge(rules, red_only, last_green_commit=None)
    assert "no last good commit" in result.missing_evidence


@pytest.mark.parametrize("change", [
    {"failure_id": "someone-else"},
    {"test_id": "t.py::another_test"},
    {"commit": "999999"},
])
def test_runs_from_another_failure_are_refused(rules, change):
    results = runs(("passed", ALONE))
    with pytest.raises(ValueError):
        verdict(mock_record(), [results[0].model_copy(update=change)], rules)


def test_the_same_run_twice_is_refused(rules):
    results = runs(("passed", ALONE), ("failed", ALONE))
    with pytest.raises(ValueError, match="twice"):
        verdict(mock_record(), results + results[1:], rules)


def test_same_inputs_give_the_same_verdict(rules):
    results = runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE))
    assert judge(rules, results) == judge(rules, list(results))


def test_engine_does_no_io_and_never_reads_labels():
    engine = (WITNESS / "verdict.py").read_text(encoding="utf-8")
    assert not re.search(r"\b(open|subprocess|requests|socket|anthropic|Path)\b", engine)
    for source in WITNESS.rglob("*.py"):
        text = source.read_text(encoding="utf-8")
        assert "eval/" not in text and "labels" not in text, source


# IDoFT Utter-More @418cf5f test_saving_utterances[csv_test-csv-None], OD-Brit:
# alone 0/6, with its file 2/2, shuffled 1/5, the same failure on the last good commit.
BRITTLE = runs(*[("failed", ALONE)] * 6, *[("passed", FILE)] * 2,
               ("passed", shuffled(1)), *[("failed", shuffled(s)) for s in (2, 3, 4, 5)],
               BEFORE)


def test_order_dependent_test_is_a_flake(rules):
    result = judge(rules, BRITTLE)
    assert (result.verdict, result.action) == ("flake", "quarantine_pr")
    assert (result.pass_count, result.fail_count) == (3, 10)
    # The alone failures, the order passes and the last good commit.
    assert set(result.evidence) == {f"r{n}" for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 14)}


def test_order_dependent_reason_names_the_order_evidence(rules):
    from witness.verdict import order_reason
    reason = order_reason(mock_record(), BRITTLE, rules)
    assert reason == ("order-dependent flake: fails alone every time (0/6 passed); "
                      "with its file 2/2 passed; shuffled 1/5 passed; "
                      "the same failure on the last good commit (1 run(s))")


@pytest.mark.parametrize("change,missing", [
    # Passes on the last good commit: may be a new bug that needs other tests.
    (lambda rs: rs[:-1] + [mock_run(f"g{n}", "passed", ALONE, n, GREEN)
                           for n in range(1, 5)],
     "new intermittent bug"),
    (lambda rs: rs[:-1], "not run on the last good commit"),
    # Fewer runs alone than rules ask for.
    (lambda rs: rs[1:], None),
])
def test_order_dependent_flake_needs_every_part(rules, change, missing):
    result = judge(rules, change(BRITTLE))
    assert result.verdict == "unknown"
    if missing:
        assert missing in result.missing_evidence


def test_order_rule_needs_no_pass_alone_and_no_pass_in_parallel(rules):
    from witness.harness.axes import parallel
    # A pass in parallel is not order evidence: the rule must not fire.
    in_parallel = runs(*[("failed", ALONE)] * 6, ("passed", parallel(2)), BEFORE)
    assert judge(rules, in_parallel).verdict == "unknown"
