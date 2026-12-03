import subprocess
import sys
from pathlib import Path

import pytest

from witness.rules import load_rules
from witness.schemas import RunResult

RULES_FILE = Path(__file__).parents[1] / "rules.yaml"


def git(repo, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    return subprocess.run(
        ["git", *identity, *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def head(repo):
    return git(repo, "rev-parse", "HEAD")


def commit_all(repo):
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change")
    return head(repo)


def make_venv(folder):
    """Return (python, site-packages) of a new, empty venv."""
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", folder], check=True)
    python = folder / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    packages = subprocess.run(
        [python, "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    return python, packages


@pytest.fixture
def git_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    return repo


@pytest.fixture
def rules():
    return load_rules(RULES_FILE)


def fake_runner(outcome_for):
    """outcome_for(axis, number of this run) -> outcome."""
    count = 0

    def run(setting, attempt):
        nonlocal count
        count += 1
        outcome = outcome_for(setting.axis, count)
        return RunResult(
            run_id=f"MOCK-{count}", failure_id="MOCK", commit="abc123",
            test_id="t.py::test_x", axis=setting.axis, attempt=attempt,
            seed=setting.seed, workers=setting.workers, env=setting.env,
            outcome=outcome, duration_s=0.0, output_tail="[MOCK]",
            exit_status={"timeout": None, "failed": 1, "error": 4}.get(outcome, 0),
        )

    return run
