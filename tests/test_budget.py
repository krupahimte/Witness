"""Most tests use a fake runner; one runs real tests in real git repos."""

import sys
from collections import Counter
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from conftest import GREEN, RED, RULES_FILE, commit_all, fake_runner, mock_record
from witness.harness.budget import investigate
from witness.harness.runner import run_single_test
from witness.harness.worktree import WorktreeError
from witness.rules import Rules
from witness.verdict import verdict


def outcomes(*sequence):
    """Outcomes for the runs on the failing commit, in order; then passes."""
    return lambda setting, n: sequence[n - 1] if n <= len(sequence) else "passed"


def run_case(rules, outcome_for, green=lambda n: "passed", **record_changes):
    record = mock_record(**record_changes)
    done = investigate(rules, fake_runner(outcome_for, green), record)
    return done, verdict(record, done.results, rules)


def test_full_plan_matches_the_agreed_shares(rules):
    done, _ = run_case(rules, lambda setting, n: "passed")
    assert Counter(r.axis for r in done.results) == {
        "repeat": 6, "environment": 3, "isolation": 2, "shuffled_order": 5, "xdist": 4,
    }
    assert done.stop_reason == "budget_used"
    assert len({(r.axis, r.attempt) for r in done.results}) == 20
    assert len({r.seed for r in done.results if r.axis == "shuffled_order"}) == 5
    assert {r.workers for r in done.results if r.axis == "xdist"} == {2, 4}
    assert len({r.env["TZ"] for r in done.results if r.axis == "environment"}) == 3


def test_budget_is_a_hard_limit(rules):
    small = rules.model_copy(update={"rerun_budget": 7})
    done, _ = run_case(small, lambda setting, n: "failed")  # would want 12 runs
    assert (len(done.results), done.stop_reason) == (7, "budget_used")


def order_problem(setting, n):
    """Fails only under shuffle seed 2."""
    return "failed" if setting.axis == "shuffled_order" and setting.seed == 2 else "passed"


@pytest.mark.parametrize("outcome_for,green,runs,reason,answer", [
    # Random flake: a pass and two matching failures alone.
    (outcomes("passed", "failed", "passed", "failed"), None, 4, "enough_evidence", "flake"),
    # Real bug: 6 alone + 4 on the good commit + 2 whole-file.
    (lambda s, n: "failed", None, 12, "enough_evidence", "regression"),
    # Missing file on this computer: also fails on the good commit.
    (lambda s, n: "failed", lambda n: "failed", 7, "answer_certain", "unknown"),
    # Person B's case: a different error stops it at once.
    (outcomes("passed", "passed", "different"), None, 3, "answer_certain", "unknown"),
    # Order problem: seed 2 fails, is repeated, fails again (proof B).
    (order_problem, None, 14, "enough_evidence", "flake"),
    # Never reproduced.
    (lambda s, n: "passed", None, 20, "budget_used", "unknown"),
    # Skips, errors and timeouts never count as passes.
    (lambda s, n: "failed" if n in (1, 5) else "skipped", None, 20,
     "budget_used", "unknown"),
])
def test_when_to_stop_and_the_answer(rules, outcome_for, green, runs, reason, answer):
    done, result = run_case(rules, outcome_for, green or (lambda n: "passed"))
    assert (len(done.results), done.stop_reason, result.verdict) == (runs, reason, answer)


def test_a_failing_seed_is_repeated_once(rules):
    done, _ = run_case(rules, order_problem)
    seeds = [r.seed for r in done.results if r.axis == "shuffled_order"]
    assert seeds == [1, 2, 2]


def test_timezone_failures_are_not_repeated_and_stay_unknown(rules):
    done, result = run_case(
        rules, lambda s, n: "failed" if s.axis == "environment" else "passed"
    )
    zones = [r.env["TZ"] for r in done.results if r.axis == "environment"]
    assert len(set(zones)) == 3
    assert result.verdict == "unknown"
    assert "time zone" in result.missing_evidence


def test_good_commit_checked_only_after_every_run_alone_fails(rules):
    done, _ = run_case(rules, outcomes(*["failed"] * 5, "passed"))
    assert not any(r.commit == GREEN for r in done.results)
    done, _ = run_case(rules, lambda s, n: "failed")
    commits = [r.commit for r in done.results]
    assert commits == [RED] * 6 + [GREEN] * 4 + [RED] * 2
    assert [r.axis for r in done.results][-2:] == ["isolation", "isolation"]


@pytest.mark.parametrize("problem,note", [
    ("missing", "no last good commit is known"),
    ("unusable", "could not be used"),
])
def test_missing_good_commit_does_not_crash(rules, problem, note):
    always_fails = fake_runner(lambda s, n: "failed")

    def run(setting, attempt, commit):
        if commit == GREEN:
            raise WorktreeError("not on this computer")
        return always_fails(setting, attempt, commit)

    changes = {"last_green_commit": None} if problem == "missing" else {}
    record = mock_record(**changes)
    done = investigate(rules, run, record)
    assert note in done.control_note
    assert len(done.results) == 20  # carried on with the normal plan
    assert verdict(record, done.results, rules).verdict == "unknown"


def test_axis_that_keeps_breaking_is_skipped(rules):
    broken = {"shuffled_order": "error", "xdist": "timeout"}
    done, _ = run_case(rules, lambda s, n: broken.get(s.axis, "passed"))
    used = Counter(r.axis for r in done.results)
    assert (used["shuffled_order"], used["xdist"]) == (2, 2)
    assert done.skipped_axes == ["shuffled_order", "xdist"]
    assert done.stop_reason == "plan_finished"


def test_new_order_changes_order_but_not_run_counts(rules):
    order = ["shuffled_order", "repeat", "xdist", "isolation", "environment"]
    done = investigate(rules, fake_runner(lambda s, n: "passed"), mock_record(), order)
    assert list(dict.fromkeys(r.axis for r in done.results)) == order
    assert dict(Counter(r.axis for r in done.results)) == rules.axis_runs


@pytest.mark.parametrize("order", [
    [], ["repeat"], ["repeat"] * 5,
    ["repeat", "environment", "isolation", "shuffled_order", "xdist", "repeat"],
])
def test_bad_order_is_refused_before_any_run(rules, order):
    def must_not_run(setting, attempt, commit):
        raise AssertionError("a run was started")

    with pytest.raises(ValueError, match="exactly once"):
        investigate(rules, must_not_run, mock_record(), order)


@pytest.mark.parametrize("change", [
    {"rerun_budget": 0}, {"rerun_budget": 2000}, {"rerun_budget": True},
    {"rerun_budgt": 20},
    {"stop_after_failures": 0},
    {"control_runs": -1}, {"control_runs": 50},
    {"axis_order": ["repeat", "repeat", "isolation", "xdist", "environment"]},
    {"axis_runs": {"repeat": 20}},
    {"axis_runs": {"repeat": -1, "environment": 3, "isolation": 2,
                   "shuffled_order": 5, "xdist": 4}},
    {"quarantine_expiry_days": 0},
])
def test_bad_settings_are_refused(change):
    settings = yaml.safe_load(RULES_FILE.read_text(encoding="utf-8"))
    with pytest.raises(ValidationError):
        Rules.model_validate(settings | change)


def real_runner(repo, test_id):
    def run(setting, attempt, commit):
        return run_single_test(
            repo_dir=repo, python=Path(sys.executable), failure_id="MOCK",
            commit=commit, test_id=test_id, attempt=attempt, setting=setting,
        )
    return run


def test_real_runs_find_an_order_problem(rules, git_repo):
    (git_repo / "test_t.py").write_text(
        "STATE = []\n"
        "def test_victim(): assert not STATE\n"
        "def test_polluter(): STATE.append(1)\n"
    )
    commit = commit_all(git_repo)
    record = mock_record(
        commit=commit, last_green_commit=None, test_id="test_t.py::test_victim",
        stack_frames=[{"file": "test_t.py", "symbol": "test_victim", "line": 2}],
    )
    done = investigate(rules, real_runner(git_repo, record.test_id), record)
    result = verdict(record, done.results, rules)
    assert result.verdict == "flake", [(r.axis, r.outcome) for r in done.results]
    # Passes alone; fails twice after its file, where the target now runs last.
    assert [r.outcome for r in done.results if r.axis == "isolation"] == ["failed"] * 2


def test_real_runs_prove_a_regression(rules, git_repo):
    code = git_repo / "price.py"
    code.write_text("def total(x):\n    return x + 10\n")
    (git_repo / "test_price.py").write_text(
        "from price import total\n"
        "def test_total(): assert total(100) == 110\n"
    )
    good = commit_all(git_repo)
    code.write_text("def total(x):\n    return x\n")  # the bug
    bad = commit_all(git_repo)
    record = mock_record(
        commit=bad, last_green_commit=good, test_id="test_price.py::test_total",
        error_signature="AssertionError: assert 100 == 110",
        stack_frames=[{"file": "test_price.py", "symbol": "test_total", "line": 2}],
    )
    done = investigate(rules, real_runner(git_repo, record.test_id), record)
    result = verdict(record, done.results, rules)
    assert result.verdict == "regression", [(r.commit[:6], r.outcome) for r in done.results]
    assert len(done.results) == 12
