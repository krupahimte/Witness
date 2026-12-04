import re
import shutil
import site
import sys
from pathlib import Path

import pytest

from conftest import commit_all, head, make_venv
from witness.harness.axes import (
    AxisRun, environment, isolation, parallel, repeat, shuffled,
)
from witness.harness.runner import run_single_test

ORDER = '''
STATE = []
def test_early_victim(): assert not STATE
def test_first(): pass
def test_polluter(): STATE.append(1)
def test_victim(): assert not STATE
def test_always_bad(): assert False
def test_last(): pass
'''

ALONE = '''
import random, time
def test_coin(): assert random.random() < 0.5
def test_random_value(): assert random.random() == -1
def test_utc(): assert time.localtime(0).tm_hour == 0
'''

# Passes when the tests take turns; fails when they run at the same time.
PARALLEL = '''
import time
from pathlib import Path

def wait_for(name):
    end = time.monotonic() + 3
    while time.monotonic() < end:
        if Path(name).exists():
            return True
        time.sleep(0.05)
    return False

def test_target():
    Path("target_started").touch()
    assert not wait_for("clash")

def test_neighbour():
    if wait_for("target_started"):
        Path("clash").touch()
'''


@pytest.fixture
def repo(git_repo):
    (git_repo / "test_order.py").write_text(ORDER)
    (git_repo / "test_alone.py").write_text(ALONE)
    (git_repo / "test_parallel.py").write_text(PARALLEL)
    commit_all(git_repo)
    return git_repo


def run(repo, test_id, setting, python=sys.executable):
    return run_single_test(
        repo_dir=repo, python=Path(python), failure_id="f1", commit=head(repo),
        test_id=test_id, attempt=1, setting=setting,
    )


def test_repeat_can_show_both_outcomes(repo):
    seen = set()
    for _ in range(20):
        seen.add(run(repo, "test_alone.py::test_coin", repeat()).outcome)
        if len(seen) == 2:
            break
    assert seen == {"passed", "failed"}


def test_isolation_shows_damage_from_the_same_file(repo):
    victim = "test_order.py::test_victim"
    assert run(repo, victim, repeat()).outcome == "passed"
    after_file = run(repo, victim, isolation())
    assert after_file.outcome == "failed"
    assert {t.partition("::")[0] for t in after_file.order} == {"test_order.py"}


def test_isolation_runs_the_target_last(repo):
    # Damage comes from a test that is later in the file than the target.
    victim = "test_order.py::test_early_victim"
    assert run(repo, victim, repeat()).outcome == "passed"
    result = run(repo, victim, isolation())
    assert result.outcome == "failed", result.output_tail
    assert result.order[-1] == victim
    assert len(result.order) == 6  # the whole file still ran


def test_failing_neighbour_does_not_change_our_outcome(repo):
    result = run(repo, "test_order.py::test_first", isolation())
    assert (result.outcome, result.exit_status) == ("passed", 1)


def test_shuffle_is_repeatable_and_outcome_follows_the_order(repo):
    polluter, victim = "test_order.py::test_polluter", "test_order.py::test_victim"
    results = [run(repo, victim, shuffled(seed)) for seed in (1, 1, 2, 3, 4, 5)]
    assert results[0].order == results[1].order
    assert len({tuple(r.order) for r in results}) > 1
    for r in results:
        damaged = r.order.index(polluter) < r.order.index(victim)
        assert r.outcome == ("failed" if damaged else "passed"), r.output_tail


def test_shuffle_does_not_freeze_random_numbers(repo):
    tails = [run(repo, "test_alone.py::test_random_value", shuffled(7)).output_tail
             for _ in range(2)]
    values = [re.search(r"assert (0\.\d+|\d\S*e-\d+) == -1", t).group(1) for t in tails]
    assert values[0] != values[1]


def test_parallel_reveals_a_clash(repo):
    target = "test_parallel.py::test_target"
    assert run(repo, target, isolation()).outcome == "passed"
    result = run(repo, target, parallel(2))
    assert (result.outcome, result.workers) == ("failed", 2), result.output_tail
    # Details still arrive when the test ran in a worker process.
    assert result.failure_signature.frames[-1].symbol == "test_target"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows ignores TZ")
def test_timezone_changes_and_fake_timezone_is_an_error(repo):
    utc = "test_alone.py::test_utc"
    assert run(repo, utc, environment("UTC")).outcome == "passed"
    india = run(repo, utc, environment("Asia/Kolkata"))
    assert india.outcome == "failed", india.output_tail
    assert india.env == {"TZ": "Asia/Kolkata", "LC_ALL": "C.UTF-8"}

    fake = run(repo, utc, environment("Not/AZone"))
    assert fake.outcome == "error"
    assert "environment change failed" in fake.output_tail
    fake = run(repo, utc, AxisRun("environment", env={"LC_ALL": "xx_XX.UTF-8"}))
    assert fake.outcome == "error"


@pytest.mark.skipif(sys.platform != "win32", reason="checks the Windows refusal")
def test_windows_refuses_the_environment_axis(repo):
    result = run(repo, "test_alone.py::test_utc", environment("UTC"))
    assert result.outcome == "error"
    assert "ignores TZ" in result.output_tail


def test_missing_plugin_is_an_error_that_names_it(repo, tmp_path):
    python, packages = make_venv(tmp_path / "bare")
    host = next(Path(p) for p in site.getsitepackages() if (Path(p) / "pytest").is_dir())
    for name in ("pytest", "_pytest", "pluggy", "iniconfig", "packaging", "pygments",
                 "colorama"):
        if (host / name).is_dir():
            shutil.copytree(host / name, Path(packages, name))
    shutil.copy(host / "py.py", packages)
    for name in ("pytest", "pluggy"):  # pytest prints their versions
        for info in host.glob(f"{name}-*.dist-info"):
            shutil.copytree(info, Path(packages, info.name))
    plain = run(repo, "test_order.py::test_first", repeat(), python)
    assert plain.outcome == "passed", plain.output_tail
    for setting, plugin in ((shuffled(1), "pytest-randomly"), (parallel(2), "pytest-xdist")):
        result = run(repo, "test_order.py::test_first", setting, python)
        assert result.outcome == "error"
        assert plugin in result.output_tail
