"""Risks: a recipe that does not reproduce, wrong evidence in a PR, shell
injection through a test id, and leaking secrets into a public PR."""

import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import GREEN, RED, commit_all, git, mock_record, mock_run
from test_budget import real_runner
from test_verdict import REGRESSION, runs
from witness.harness.axes import repeat, shuffled
from witness.harness.store import record_investigation, write_recipe
from witness.repro import Recipe, build_recipe, render_markdown
from witness.verdict import verdict

ALONE = repeat()


def recipe_for(rules, results, control_note=None, **record_changes):
    record = mock_record(**record_changes)
    return build_recipe(record, results, verdict(record, results, rules), control_note)


def run_step(tree: Path, step) -> subprocess.CompletedProcess:
    """Run a recipe step as an argument list, never through a shell."""
    env = os.environ | step.env
    env["PYTHONPATH"] = step.env["PYTHONPATH"].replace(":", os.pathsep)
    return subprocess.run([sys.executable, *step.argv], cwd=tree, env=env,
                          capture_output=True, text=True, timeout=120)


def test_real_recipe_reproduces_an_order_problem(rules, git_repo, tmp_path):
    (git_repo / "test_t.py").write_text(
        "STATE = []\n"
        "def test_polluter(): STATE.append(1)\n"
        "def test_victim(): assert not STATE\n"
    )
    good = commit_all(git_repo)  # the order problem is already here
    (git_repo / "notes.txt").write_text("unrelated change\n")
    commit = commit_all(git_repo)
    record = mock_record(
        commit=commit, last_green_commit=good, test_id="test_t.py::test_victim",
        error_signature="AssertionError: assert not [1]",
        stack_frames=[{"file": "test_t.py", "symbol": "test_victim", "line": 3}],
    )
    run_dir, done = record_investigation(
        tmp_path / "runs", record, rules, real_runner(git_repo, record.test_id))
    found = verdict(record, done.results, rules)
    assert found.verdict == "flake"
    write_recipe(run_dir, build_recipe(record, done.results, found, done.control_note))

    recipe = Recipe.model_validate_json((run_dir / "recipe.json").read_bytes())
    by_axis = {step.axis: step for step in recipe.steps if step.commit == commit}
    assert [s.commit for s in recipe.steps][-1] == good  # it failed before, too
    tree = tmp_path / "repro"
    git(git_repo, "worktree", "add", "--detach", str(tree), commit)
    try:
        alone = run_step(tree, by_axis["repeat"])
        after_file = run_step(tree, by_axis["isolation"])
    finally:
        git(git_repo, "worktree", "remove", "--force", str(tree))
    assert alone.returncode == 0, alone.stdout
    assert after_file.returncode == 1 and "1 failed, 1 passed" in after_file.stdout
    assert by_axis["isolation"].outcomes == {"failed (matching)": 2}


def test_flake_proof_a_recipe(rules):
    recipe = recipe_for(rules, runs(("passed", ALONE), ("failed", ALONE),
                                    ("skipped", ALONE), ("failed", ALONE),
                                    ("failed", ALONE, GREEN)))
    step, before = recipe.steps
    assert (step.commit, step.exact, step.run_ids) == (RED, True, ["r1", "r2", "r4"])
    assert step.outcomes == {"passed": 1, "failed (matching)": 2}
    assert step.argv[-1] == "t.py::test_x"
    # The step that shows it failed before this change too.
    assert (before.commit, before.run_ids) == (GREEN, ["r5"])
    assert before.outcomes == {"failed (matching)": 1}
    assert recipe.counts[0].skipped == 1  # shown in the counts, not as evidence


def test_flake_proof_b_recipe_replays_the_recorded_order(rules):
    order = ["t.py::test_a", "t.py::test_x", "t.py::test_after"]
    seed2 = shuffled(2)
    results = [r.model_copy(update={"order": order}) if r.axis == "shuffled_order" else r
               for r in runs(("passed", ALONE), ("failed", seed2), ("failed", seed2))]
    recipe = recipe_for(rules, results)
    replay = next(s for s in recipe.steps if s.axis == "shuffled_order")
    assert replay.exact and replay.run_ids == ["r2", "r3"]
    assert replay.argv[-2:] == ["t.py::test_a", "t.py::test_x"]  # stops at the target
    assert not any(arg.startswith("--randomly-seed") for arg in replay.argv)
    assert "no:randomly" in replay.argv


def test_regression_recipe_includes_the_last_good_commit(rules):
    recipe = recipe_for(rules, REGRESSION)
    assert recipe.verdict.verdict == "regression"
    seen = [(s.commit, s.axis, s.outcomes) for s in recipe.steps]
    assert seen == [
        (RED, "repeat", {"failed (matching)": 6}),
        (GREEN, "repeat", {"passed": 4}),
        (RED, "isolation", {"failed (matching)": 2}),
    ]
    assert not recipe.steps[2].exact  # no recorded order in these mock runs


def test_awkward_test_ids_survive_quoting(rules):
    weird = """t.py::test_x[a b-'q"$(rm -rf ~);`x`]"""
    results = [r.model_copy(update={"test_id": weird}) for r in
               runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE))]
    [step] = recipe_for(rules, results, test_id=weird).steps
    assert shlex.split(step.command) == ["PYTHONPATH=.:src", "python", *step.argv]
    assert step.argv[-1] == weird
    assert "witness_probe" not in step.argv


def test_no_output_messages_or_local_paths_leak(rules, tmp_path):
    secret = "SECRET-token-123"
    results = [r.model_copy(update={"output_tail": f"{secret} /home/me/.env"})
               for r in runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE))]
    signature = results[1].failure_signature.model_copy(update={"message": secret})
    results[1] = results[1].model_copy(update={"failure_signature": signature})
    recipe = recipe_for(
        rules, results, control_note=f"could not be used: /home/me/{secret}",
        error_signature=f"AssertionError: {secret}", log_redacted=secret,
    )
    write_recipe(tmp_path, recipe)
    for name in ("recipe.md", "recipe.json"):
        text = (tmp_path / name).read_text(encoding="utf-8")
        assert secret not in text and "/home/me" not in text, name
    odd = recipe_for(rules, results, error_type=f"Bad {secret}",
                     error_signature=f"Bad {secret}")
    assert odd.original_type == "not known"


def test_same_inputs_same_recipe_and_never_overwritten(rules, tmp_path):
    results = runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE))
    first, second = recipe_for(rules, results), recipe_for(rules, list(results))
    assert first == second and render_markdown(first) == render_markdown(second)
    write_recipe(tmp_path, first)
    with pytest.raises(FileExistsError):
        write_recipe(tmp_path, second)


def test_unknown_recipe_claims_nothing(rules):
    recipe = recipe_for(rules, runs(*[("passed", ALONE)] * 3))
    text = render_markdown(recipe)
    assert recipe.steps == []
    assert "Nothing here is proven" in text and "not reproduced" in text


def test_evidence_must_be_among_the_runs(rules):
    record = mock_record()
    results = runs(("passed", ALONE), ("failed", ALONE), ("failed", ALONE))
    found = verdict(record, results, rules)
    with pytest.raises(ValueError, match="evidence"):
        build_recipe(record, results[:1], found)
