"""Each test starts real pytest runs against a small throwaway project."""

import sys
import time
from pathlib import Path

import pytest

from conftest import commit_all, head
from witness.harness.runner import check_test_id, classify, run_single_test

TARGET = '''
import os, subprocess, sys, time
import pytest

@pytest.fixture
def broken():
    raise RuntimeError("setup broke")

def test_ok(): pass
def test_bad(): assert 1 == 2
def test_skip(): pytest.skip("not here")
def test_setup(broken): pass
def test_fake_pass(): os._exit(0)
def test_no_secret(): assert "WITNESS_TEST_SECRET" not in os.environ

def test_hang():
    code = "import time; time.sleep(4); open(MARKER, 'w').close()".replace("MARKER", repr(MARKER))
    subprocess.Popen([sys.executable, "-c", code])
    time.sleep(60)

def test_leaves_a_child():
    code = "import time; time.sleep(2); open(MARKER, 'w').close()".replace("MARKER", repr(MARKER))
    subprocess.Popen([sys.executable, "-c", code])
'''
TARGET_LINES = TARGET.splitlines()


@pytest.fixture
def repo(git_repo):
    # Absolute, because the worktree itself is deleted after the run.
    marker = f"MARKER = {str(git_repo.parent / 'child_survived')!r}\n"
    (git_repo / "test_t.py").write_text(marker + TARGET)
    # If the harness obeyed this, every run would fail with a usage error.
    (git_repo / "pytest.ini").write_text("[pytest]\naddopts = --no-such-option\n")
    commit_all(git_repo)
    return git_repo


def run(repo, name, **changes):
    options = dict(
        repo_dir=repo, python=Path(sys.executable), failure_id="f1",
        commit=head(repo), test_id=f"test_t.py::{name}", attempt=1,
    )
    return run_single_test(**(options | changes))


@pytest.mark.parametrize("name,outcome", [
    ("test_ok", "passed"),
    ("test_bad", "failed"),
    ("test_skip", "skipped"),     # exits 0 but is not a pass
    ("test_setup", "error"),      # exits 1 but the test body never ran
    ("test_fake_pass", "error"),  # exits 0 by killing pytest
    ("test_missing", "error"),
])
def test_outcome(repo, name, outcome):
    result = run(repo, name)
    assert result.outcome == outcome, result.output_tail
    if outcome in ("passed", "failed"):
        assert result.order == [f"test_t.py::{name}"]  # nothing else ran


def test_failure_details_are_recorded_for_the_target(repo):
    result = run(repo, "test_bad")
    found = result.failure_signature
    assert found.error_type == "AssertionError"
    assert [(f.file, f.symbol) for f in found.frames] == [("test_t.py", "test_bad")]
    assert found.frames[0].line == TARGET_LINES.index("def test_bad(): assert 1 == 2") + 2
    assert run(repo, "test_setup").failure_signature is None  # error, not failed


def test_timeout_stops_child_processes(repo):
    started = time.monotonic()
    result = run(repo, "test_hang", timeout_s=2.5)
    assert (result.outcome, result.exit_status) == ("timeout", None)
    assert time.monotonic() - started < 10
    time.sleep(5)
    assert not (repo.parent / "child_survived").exists()


def test_child_is_stopped_after_a_normal_exit(repo):
    """Person C's finding: on Windows a child outlived a parent that exited 0."""
    assert run(repo, "test_leaves_a_child").outcome == "passed"  # exited normally
    time.sleep(4)
    assert not (repo.parent / "child_survived").exists()


def test_secrets_are_not_passed_to_the_test(repo, monkeypatch):
    monkeypatch.setenv("WITNESS_TEST_SECRET", "x")
    assert run(repo, "test_no_secret").outcome == "passed"


def test_python_that_cannot_start_still_gives_a_result(repo):
    result = run(repo, "test_ok", python=repo / "missing" / "python")
    assert result.outcome == "error"
    assert "could not start" in result.output_tail


@pytest.mark.parametrize("test_id", [
    "--collect-only", "test_t.py", "test_t.py::", "../outside.py::test_x",
])
def test_unsafe_or_whole_file_test_id_is_refused(repo, test_id):
    (repo.parent / "outside.py").write_text("def test_x(): pass")
    with pytest.raises(ValueError):
        check_test_id(repo, test_id)


def test_failing_neighbour_is_not_blamed_on_the_target():
    def phases(nodeid, call):
        return [{"nodeid": nodeid, "when": when, "outcome": outcome}
                for when, outcome in
                [("setup", "passed"), ("call", call), ("teardown", "passed")]]

    reports = phases("t.py::neighbour", "failed") + phases("t.py::target", "passed")
    assert classify(reports, "t.py::target", 1) == "passed"


def test_only_the_target_ids_own_pass_counts():
    """A whole-file run where neighbours and sibling parameters pass is not a
    pass of the target (the order proof relies on this)."""
    def phases(nodeid, call):
        return [{"nodeid": nodeid, "when": when, "outcome": outcome}
                for when, outcome in
                [("setup", "passed"), ("call", call), ("teardown", "passed")]]

    target = "t.py::test_saving_utterances[csv_test-csv-None]"
    others = (phases("t.py::test_other", "passed")
              + phases("t.py::test_saving_utterances[json_test-json-None]", "passed")
              + phases("t.py::test_saving_utterances", "passed"))
    assert classify(others, target, 0) == "error"  # the target never reported
    assert classify(others + phases(target, "failed"), target, 1) == "failed"
    assert classify(others + phases(target, "passed"), target, 0) == "passed"


def test_isolation_run_where_target_was_not_last_is_rejected():
    from witness.harness.axes import isolation
    from witness.harness.runner import setting_problem

    def setup(nodeid):
        return {"nodeid": nodeid, "when": "setup", "outcome": "passed"}

    last = [setup("t.py::other"), setup("t.py::target")]
    assert setting_problem(last, isolation(), "t.py::target") is None
    assert "did not run last" in setting_problem(last[::-1], isolation(), "t.py::target")
