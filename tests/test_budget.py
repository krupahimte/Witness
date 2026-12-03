"""Most tests use a fake runner that returns outcomes from a list."""

import sys
from collections import Counter
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from conftest import RULES_FILE, commit_all, fake_runner
from witness.harness.budget import investigate
from witness.harness.runner import run_single_test
from witness.rules import Rules


def test_full_plan_matches_the_agreed_shares(rules):
    done = investigate(rules, fake_runner(lambda axis, n: "passed"))
    assert Counter(r.axis for r in done.results) == {
        "repeat": 6, "environment": 3, "isolation": 2, "shuffled_order": 5, "xdist": 4,
    }
    assert done.stop_reason == "budget_used"
    # No two runs may share a setting and attempt, or one could be counted twice.
    assert len({(r.axis, r.attempt) for r in done.results}) == 20
    seeds = [r.seed for r in done.results if r.axis == "shuffled_order"]
    assert len(set(seeds)) == 5
    assert {r.workers for r in done.results if r.axis == "xdist"} == {2, 4}
    assert len({r.env["TZ"] for r in done.results if r.axis == "environment"}) == 3


def test_budget_is_a_hard_limit(rules):
    small = rules.model_copy(update={"rerun_budget": 7})
    done = investigate(small, fake_runner(lambda axis, n: "passed"))
    assert (len(done.results), done.stop_reason) == (7, "budget_used")


@pytest.mark.parametrize("outcomes,runs_used,reason", [
    (["failed"] * 20, 20, "budget_used"),                       # maybe a real bug
    (["failed", "passed", "failed"], 3, "enough_evidence"),
    (["failed", "failed", "failed", "passed"], 4, "enough_evidence"),
    (["failed"] + ["passed"] * 19, 20, "budget_used"),          # only one failure
    (["failed", "error", "skipped", "timeout"] * 5, 20, "budget_used"),  # no pass
    (["error", "passed", "timeout", "skipped"] * 5, 20, "budget_used"),  # no failure
])
def test_when_to_stop(rules, outcomes, runs_used, reason):
    # One axis only, so skipping a broken axis can't affect the count.
    runs = {axis: 0 for axis in rules.axis_runs} | {"repeat": 20}
    only_repeat = rules.model_copy(update={"axis_runs": runs})
    done = investigate(only_repeat, fake_runner(lambda axis, n: outcomes[n - 1]))
    assert (len(done.results), done.stop_reason) == (runs_used, reason)


def test_axis_that_keeps_breaking_is_skipped(rules):
    broken = {"shuffled_order": "error", "xdist": "timeout"}
    done = investigate(rules, fake_runner(lambda axis, n: broken.get(axis, "passed")))
    used = Counter(r.axis for r in done.results)
    assert (used["shuffled_order"], used["xdist"]) == (2, 2)
    assert done.skipped_axes == ["shuffled_order", "xdist"]
    assert done.stop_reason == "plan_finished"


def test_new_order_changes_order_but_not_run_counts(rules):
    order = ["shuffled_order", "repeat", "xdist", "isolation", "environment"]
    done = investigate(rules, fake_runner(lambda axis, n: "passed"), order)
    assert list(dict.fromkeys(r.axis for r in done.results)) == order
    assert dict(Counter(r.axis for r in done.results)) == rules.axis_runs


@pytest.mark.parametrize("order", [
    [], ["repeat"], ["repeat"] * 5,
    ["repeat", "environment", "isolation", "shuffled_order", "xdist", "repeat"],
])
def test_bad_order_is_refused_before_any_run(rules, order):
    def must_not_run(setting, attempt):
        raise AssertionError("a run was started")

    with pytest.raises(ValueError, match="exactly once"):
        investigate(rules, must_not_run, order)


@pytest.mark.parametrize("change", [
    {"rerun_budget": 0}, {"rerun_budget": 2000}, {"rerun_budget": True},
    {"rerun_budgt": 20},
    {"stop_after_failures": 0},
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


def test_real_runs_find_an_order_problem(rules, git_repo):
    (git_repo / "test_t.py").write_text(
        "STATE = []\n"
        "def test_polluter(): STATE.append(1)\n"
        "def test_victim(): assert not STATE\n"
    )
    commit = commit_all(git_repo)

    def run(setting, attempt):
        return run_single_test(
            repo_dir=git_repo, python=Path(sys.executable), failure_id="f1",
            commit=commit, test_id="test_t.py::test_victim", attempt=attempt,
            setting=setting,
        )

    done = investigate(rules, run)
    assert done.stop_reason == "enough_evidence"
    seen = {(r.axis, r.outcome) for r in done.results}
    assert ("repeat", "passed") in seen
    assert ("repeat", "failed") not in seen
    assert [r.outcome for r in done.results if r.axis == "isolation"] == ["failed"] * 2
