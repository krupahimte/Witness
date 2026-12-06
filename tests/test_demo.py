"""The demo builder (D91): the synthetic repo has the story the README tells.

No mocks: real git, real pytest, real coverage, local only. No SIE.
"""

import json
import subprocess
from pathlib import Path

import pytest

from demo.make_demo import LABEL, main as make_demo
from witness import agent
from witness.schemas import FailureRecord

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo")
    assert make_demo(["--out", str(out)]) == 0
    return out


def log(repo: Path) -> list[str]:
    return subprocess.run(["git", "log", "--format=%H %s"], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.split("\n")[:-1]


def test_demo_repo_and_records_tell_the_planned_story(demo):
    # Risk: the demo drifts (wrong commits, unlabelled, records that do not match the repo).
    commits = [line.split(" ", 1) for line in log(demo / "repo")][::-1]
    assert [s for _, s in commits] == ["start", "docs", "tweak unrelated", "change total",
                                       "add tax above total"]
    assert LABEL in (demo / "repo" / "README.md").read_text(encoding="utf-8")
    for name, test_id in [("case1-regression", "tests/test_shop.py::test_total"),
                          ("case2-flake", "tests/test_cache.py::test_cache_is_warm")]:
        record = FailureRecord.model_validate_json(
            (demo / "records" / f"{name}.json").read_text(encoding="utf-8"))
        assert (record.test_id, record.commit, record.last_green_commit) == (
            test_id, commits[-1][0], commits[0][0])
        assert "SYNTHETIC" in record.log_redacted
    commands = (demo / "COMMANDS.md").read_text(encoding="utf-8")
    assert f"Culprit commit (case 1): {commits[3][0]}" in commands


def test_demo_refuses_a_folder_that_is_not_empty(demo):
    # Risk: a second run mixes two demo repos in one folder.
    with pytest.raises(SystemExit, match="not empty"):
        make_demo(["--out", str(demo)])


def test_demo_case1_escalates_and_puts_the_culprit_first(demo, capsys):
    # Risk: the headline demo (regression refusal with suspects) breaks without anyone noticing.
    runs = demo / "runs-case1"
    assert agent.main(["triage", "--record", str(demo / "records" / "case1-regression.json"),
                       "--repo", str(demo / "repo"), "--runs", str(runs),
                       "--rules", str(ROOT / "rules.yaml")]) == 0
    (run_dir,) = runs.iterdir()
    report = json.loads((run_dir / agent.TRIAGE_FILE).read_text(encoding="utf-8"))
    assert (report["outcome"], report["verdict"]["verdict"]) == ("escalation", "regression")
    assert not (run_dir / "proposal.md").exists()
    culprit = log(demo / "repo")[1].split(" ", 1)[0]
    suspects = json.loads((run_dir / "suspects.json").read_text(encoding="utf-8"))["suspects"]
    assert suspects[0] == {"commit": culprit, "symbol": "shop.py::total", "score": 1.0}
    assert all(s["score"] < 1.0 for s in suspects[1:])
