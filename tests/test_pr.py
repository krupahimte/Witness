"""Risks: something is published without a person's approval or past the
guard, the wrong run (not a proven flake) is quarantined, the developer's
checkout is touched, main is pushed to, a PR is made twice, or a step is
missing from the audit log.

Real git on throwaway repos; the "remote" is a local bare repo. MOCK: `gh`
(never run; its output is canned), the guard model, and the person's typing.
No network, no SIE calls.
"""

from datetime import date, timedelta

import pytest

from conftest import fake_runner, git, head, mock_record
from test_agent import FLAKE, REGRESSION
from test_model_gate import JAILBREAK, SAFE, MockGuard
from witness.agent import NoGuard, triage
from witness.audit import load_audit, verify_audit
from witness.guard.allowlist import check
from witness.pr import (
    APPROVAL_FILE, BODY_FILE, CREATED_FILE, PR_FILE, PRError, approve, main, prepare,
    run_command,
)

TEST_FILE = "import os\n\n\ndef test_x():\n    assert os.environ.get('NEVER_SET')\n"
URL = "https://github.com/mock/repo/pull/7"
GIT = ["git", "-c", "core.hooksPath=/dev/null"]


class Runner:
    """Real commands, except gh, which is a MOCK that prints a PR URL."""

    def __init__(self):
        self.argvs = []

    def __call__(self, argv, cwd, **options):
        self.argvs.append(list(argv))
        if argv[0] == "gh":
            return f"Creating pull request...\n{URL}\n"
        return run_command(argv, cwd, **options)

    def ran(self, word):
        return [a for a in self.argvs if word in a]


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "user.email", "t@example.invalid")
    (repo / "t.py").write_text(TEST_FILE, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "start")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    return repo


def triaged(tmp_path, rules, scenario=FLAKE):
    run_dir, _ = triage(mock_record(), rules, tmp_path / "runs", fake_runner(*scenario),
                        today=date.today())
    return run_dir


@pytest.fixture
def prepared(tmp_path, rules, repo):
    run_dir = triaged(tmp_path, rules)
    runner = Runner()
    pr = prepare(run_dir, repo, "@owner", "#12", run=runner)
    return run_dir, pr, runner


# ---- prepare ----------------------------------------------------------------------


def test_prepare_makes_a_local_branch_and_leaves_the_checkout_alone(tmp_path, rules, repo):
    before = head(repo)
    run_dir = triaged(tmp_path, rules)
    pr = prepare(run_dir, repo, "@owner", "#12", run=Runner())
    assert head(repo) == before and git(repo, "status", "--porcelain") == ""
    assert (repo / "t.py").read_text(encoding="utf-8") == TEST_FILE
    assert git(repo, "rev-parse", pr.branch) == pr.commit
    assert git(repo, "rev-parse", f"{pr.commit}^") == before
    assert sorted(git(repo, "show", "--name-only", "--format=", pr.commit).split()) == [
        "conftest.py", "t.py", "witness_quarantine.py"]
    edited = git(repo, "show", f"{pr.commit}:t.py")
    assert f'@pytest.mark.quarantined(until="{pr.until}", issue="#12")' in edited
    assert "1 xfailed" in pr.hook_check  # the hook really ran on the real failing test
    assert git(tmp_path / "remote.git", "branch", "--list") == ""  # nothing published


def test_prepare_writes_the_body_and_logs_each_step(prepared):
    run_dir, pr, runner = prepared
    body = (run_dir / BODY_FILE).read_text(encoding="utf-8")
    for fact in (pr.until, "@owner", "#12", "Reproduction recipe", "Witness never merges",
                 "failed the same way"):
        assert fact in body
    entries, problems = verify_audit(run_dir)
    assert problems == [] and entries[-1].kind == "proposal"
    logged = [e.details["argv"] for e in entries if e.kind == "action"]
    assert logged == [a for a in runner.argvs]  # every command logged, none extra
    assert all(e.actor == "witness" for e in entries if e.kind == "action")


def test_regression_run_is_never_quarantined(tmp_path, rules, repo):
    run_dir = triaged(tmp_path, rules, REGRESSION)
    with pytest.raises(PRError, match="no quarantine proposal"):
        prepare(run_dir, repo, "@owner", "#12", run=Runner())
    assert git(repo, "branch", "--list", "witness/*") == ""


def test_a_hand_edited_verdict_is_caught(tmp_path, rules, repo):
    """A flake run whose agent_report.json was changed afterwards to name a regression."""
    run_dir = triaged(tmp_path, rules)
    report = run_dir / "agent_report.json"
    report.write_text(report.read_text(encoding="utf-8").replace('"flake"', '"regression"'),
                      encoding="utf-8")
    with pytest.raises((PRError, ValueError)):
        prepare(run_dir, repo, "@owner", "#12", run=Runner())
    assert git(repo, "branch", "--list", "witness/*") == ""


def test_expired_proposal_is_refused(tmp_path, rules, repo):
    run_dir = triaged(tmp_path, rules)
    with pytest.raises(PRError, match="expiry"):
        prepare(run_dir, repo, "@o", "#1", today=date.today() + timedelta(days=60),
                run=Runner())


def test_damaged_audit_log_stops_prepare(tmp_path, rules, repo):
    run_dir = triaged(tmp_path, rules)
    with (run_dir / "audit.jsonl").open("a", encoding="utf-8") as log:
        log.write('{"edited": true}\n')
    assert main(["prepare", "--run", str(run_dir), "--repo", str(repo), "--owner", "@o",
                 "--issue", "#1"], run=Runner()) == 2
    assert git(repo, "branch", "--list", "witness/*") == ""


def test_one_pr_per_run_and_an_existing_branch_is_not_overwritten(tmp_path, rules, repo,
                                                                    prepared):
    run_dir, pr, _ = prepared
    with pytest.raises(PRError, match="already prepared"):
        prepare(run_dir, repo, "@owner", "#12", run=Runner())
    other = triaged(tmp_path, rules)  # a second run for the same test, same day
    with pytest.raises(PRError, match="git failed"):
        prepare(other, repo, "@owner", "#12", run=Runner())
    assert git(repo, "rev-parse", pr.branch) == pr.commit
    assert not (other / PR_FILE).exists()


def test_owner_text_that_could_break_the_marker_is_refused(tmp_path, rules, repo):
    with pytest.raises(PRError, match="owner"):
        prepare(triaged(tmp_path, rules), repo, '@o"', "#1", run=Runner())


# ---- approve ----------------------------------------------------------------------


def test_approve_publishes_only_after_guard_and_person(prepared, repo, tmp_path):
    run_dir, pr, runner = prepared
    asked = []
    url = approve(run_dir, repo, MockGuard(), lambda q: asked.append(q) or "test_x",
                  run=runner, show=lambda s: None)
    assert url == URL and len(asked) == 1
    assert git(tmp_path / "remote.git", "rev-parse", pr.branch) == pr.commit
    gh = runner.ran("gh")
    assert gh == [["gh", "pr", "create", "--base", "main", "--head", pr.branch, "--title",
                   pr.title, "--body-file", str((run_dir / BODY_FILE).resolve())]]
    kinds = [e.kind for e in load_audit(run_dir)]
    tail = kinds[kinds.index("human_approval") - 1:]
    assert tail == ["text", "human_approval", "action", "action", "pr_created"]
    assert (run_dir / APPROVAL_FILE).exists() and (run_dir / CREATED_FILE).exists()


def nothing_published(runner, tmp_path, pr):
    return runner.ran("push") == [] and runner.ran("gh") == [] and \
        git(tmp_path / "remote.git", "branch", "--list") == ""


def test_no_guard_means_no_publish_and_no_question(prepared, repo, tmp_path):
    run_dir, pr, runner = prepared
    entries = len(load_audit(run_dir))
    with pytest.raises(PRError, match="needs a guard model"):  # says how to fix it
        approve(run_dir, repo, NoGuard(), lambda q: pytest.fail("asked"), run=runner)
    assert nothing_published(runner, tmp_path, pr)
    assert len(load_audit(run_dir)) == entries  # refused before doing anything


def test_guard_refusing_the_text_stops_before_asking(prepared, repo, tmp_path):
    run_dir, pr, runner = prepared
    with pytest.raises(PRError, match="refused"):
        approve(run_dir, repo, MockGuard(SAFE, JAILBREAK), lambda q: pytest.fail("asked"),
                run=runner, show=lambda s: None)
    assert nothing_published(runner, tmp_path, pr)
    assert not (run_dir / APPROVAL_FILE).exists()


@pytest.mark.parametrize("answer", ["", "yes", "y", "TEST_X", "test_x2"])
def test_anything_but_the_test_name_is_not_an_approval(prepared, repo, tmp_path, answer):
    run_dir, pr, runner = prepared
    with pytest.raises(PRError, match="not approved"):
        approve(run_dir, repo, MockGuard(), lambda q: answer, run=runner, show=lambda s: None)
    assert nothing_published(runner, tmp_path, pr)
    last = load_audit(run_dir)[-1]
    assert (last.kind, last.actor, last.allowed) == ("human_approval", "human", False)


def test_a_branch_changed_after_review_is_not_published(prepared, repo, tmp_path):
    run_dir, pr, runner = prepared
    git(repo, "branch", "-f", pr.branch, "main")  # someone moves it
    with pytest.raises(PRError, match="moved"):
        approve(run_dir, repo, MockGuard(), lambda q: "test_x", run=runner, show=lambda s: None)
    assert nothing_published(runner, tmp_path, pr)


def test_second_approve_is_refused(prepared, repo):
    run_dir, _, runner = prepared
    approve(run_dir, repo, MockGuard(), lambda q: "test_x", run=runner, show=lambda s: None)
    with pytest.raises(PRError, match="already approved"):
        approve(run_dir, repo, MockGuard(), lambda q: "test_x", run=runner, show=lambda s: None)
    assert len(runner.ran("gh")) == 1


# ---- the new allow rules (D74) ------------------------------------------------------

BRANCH = "witness/quarantine-test_x-20261206"


@pytest.mark.parametrize("argv", [
    [*GIT, "push", "origin", BRANCH],
    [*GIT, "branch", BRANCH, "a" * 40],
    [*GIT, "commit", "--quiet", "-m", "Quarantine t.py::test_x until 2026-12-20"],
    [*GIT, "add", "--", "t.py", "conftest.py", "witness_quarantine.py"],
    ["gh", "pr", "create", "--base", "main", "--head", BRANCH, "--title",
     "Quarantine t.py::test_x until 2026-12-20", "--body-file", "/runs/x/pr_body.md"],
])
def test_pr_commands_are_allowed(argv):
    assert check(argv).allowed, check(argv)


@pytest.mark.parametrize("argv", [
    [*GIT, "push", "origin", "main"],
    [*GIT, "push", "origin", f"{BRANCH}:main"],
    [*GIT, "push", "--force", "origin", BRANCH],
    [*GIT, "push", "origin", "+" + BRANCH],
    [*GIT, "push", "origin", "feature/x"],                    # not a witness branch
    [*GIT, "push", "origin", "release/v1-20261206"],
    [*GIT, "branch", "release/v1-20261206", "a" * 40],
    [*GIT, "branch", "-f", BRANCH, "a" * 40],
    [*GIT, "branch", "main", "a" * 40],
    [*GIT, "add", "--", "/etc/passwd"],
    [*GIT, "add", "-A"],
    [*GIT, "commit", "--quiet", "-m", "anything else"],
    [*GIT, "commit", "--quiet", "--amend", "-m", "Quarantine x"],
    ["gh", "pr", "merge", "7"],
    ["gh", "pr", "create", "--base", "main", "--head", "main", "--title", "Quarantine x",
     "--body-file", "/r/pr_body.md"],
    ["gh", "pr", "create", "--base", "main", "--head", BRANCH, "--title", "Quarantine x",
     "--body-file", "/r/pr_body.md", "--draft=false"],
])
def test_other_publishing_commands_are_denied(argv):
    assert not check(argv).allowed, argv
