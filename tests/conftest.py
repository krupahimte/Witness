import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from witness.harness.axes import AxisRun
from witness.rules import load_rules
from witness.schemas import FailureRecord, RunResult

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


RED, GREEN = "abc123", "def456"  # failing commit, last good commit
MATCH = {"error_type": "AssertionError", "message": "expected 3 got 2",
         "frames": [{"file": "t.py", "symbol": "test_x", "line": 10}]}
OTHER = {"error_type": "ConnectionError", "message": "refused",
         "frames": [{"file": "src/client.py", "symbol": "Client.send", "line": 40}]}


def mock_record(**changes):
    """A MOCK FailureRecord whose original error is MATCH."""
    data = dict(
        failure_id="MOCK", repo="mock/repo", commit=RED, last_green_commit=GREEN,
        failed_at=datetime(2026, 12, 1, tzinfo=UTC), test_id="t.py::test_x",
        error_signature="AssertionError: expected 3 got 2", error_type="AssertionError",
        stack_frames=MATCH["frames"], log_redacted="[MOCK]", infra_signal=False,
    )
    return FailureRecord(**(data | changes))


def mock_run(run_id, outcome, setting=None, attempt=1, commit=RED):
    """outcome: passed, failed (matches the original), different, skipped,
    error or timeout."""
    setting = setting or AxisRun("repeat")
    signature = {"failed": MATCH, "different": OTHER}.get(outcome)
    outcome = "failed" if outcome == "different" else outcome
    return RunResult(
        run_id=run_id, failure_id="MOCK", commit=commit, test_id="t.py::test_x",
        axis=setting.axis, attempt=attempt, seed=setting.seed,
        workers=setting.workers, env=setting.env, outcome=outcome,
        exit_status={"timeout": None, "failed": 1, "error": 4}.get(outcome, 0),
        duration_s=0.0, output_tail="[MOCK]", failure_signature=signature,
    )


def fake_runner(outcome_for, green_outcome=lambda n: "passed"):
    """outcome_for(setting, number of this run on the failing commit) -> outcome.

    Runs on the last good commit get green_outcome(number of that run)."""
    counts = {"all": 0, RED: 0, GREEN: 0}

    def run(setting, attempt, commit):
        counts["all"] += 1
        counts[commit] += 1
        n = counts[commit]
        outcome = green_outcome(n) if commit == GREEN else outcome_for(setting, n)
        return mock_run(f"MOCK-{counts['all']}", outcome, setting, attempt, commit)

    return run
