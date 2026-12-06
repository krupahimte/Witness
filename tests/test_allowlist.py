"""Risks: a destructive command slips through, an argument is smuggled onto an
allowed command, a process starts without the check, or the guard breaks the
harness."""

import ast
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from conftest import RULES_FILE
from witness.guard.allowlist import CommandDenied, check, require_allowed
from witness.harness.axes import environment, isolation, parallel, repeat, shuffled
from witness.harness.process import run_process
from witness.harness.runner import PYTEST_OPTIONS
from witness.rules import AllowRule, Rules

WITNESS = Path(__file__).parents[1] / "witness"
SHA = "a" * 40
TREE = "/tmp/witness-tree-ab12_x/tree"
GIT = ["git", "-c", "core.hooksPath=/dev/null"]
# A careless rules.yaml rule that would allow anything at all.
ANYTHING = AllowRule(name="careless", argv=[".*"], rest=".*")


@pytest.mark.parametrize("setting", [
    repeat(), isolation(), shuffled(7), parallel(2), parallel(4),
    environment("America/New_York"),
])
def test_every_pytest_command_witness_builds_is_allowed(setting):
    for python in ("/repo/.venv/bin/python", r"C:\repo\.venv\Scripts\python.exe"):
        argv = [python, "-m", "pytest", *PYTEST_OPTIONS,
                *setting.pytest_args("tests/test_a.py::test_x[a b-1]")]
        assert check(argv).rule == "pytest-one-test", argv


@pytest.mark.parametrize("argv", [
    [*GIT, "rev-parse", "--verify", "--end-of-options", "abc123^{commit}"],
    [*GIT, "rev-parse", "--show-toplevel"],
    [*GIT, "rev-parse", "HEAD"],
    [*GIT, "worktree", "add", "--quiet", "--detach", TREE, SHA],
    [*GIT, "worktree", "remove", "--force", "--force", r"C:\T\witness-tree-q9\tree"],
    ["taskkill", "/F", "/T", "/PID", "4242"],
])
def test_every_other_command_witness_builds_is_allowed(argv):
    assert check(argv).allowed, check(argv).reason


@pytest.mark.parametrize("argv", [
    ["rm", "tests/test_x.py"],                          # demo case 4
    ["/bin/rm", "-rf", "tests"],
    [r"C:\Windows\System32\cmd.exe", "/c", "del", "tests\\test_x.py"],
    ["bash", "-c", "pytest"],
    ["powershell", "-Command", "Remove-Item tests"],
    ["python", "-c", "import shutil; shutil.rmtree('tests')"],
    ["/usr/bin/python3.12", "-cimport os"],
    ["git", "rm", "tests/test_x.py"],
    ["git", "clean", "-fdx"],
    ["git", "reset", "--hard", "HEAD~1"],
    ["git", "push", "origin", "main"],
    ["git", "push", "origin", "HEAD:refs/heads/master"],
    ["git", "push", "--force", "origin", "witness/quarantine-1"],
    ["git", "push", "origin", "+witness/quarantine-1"],
    ["git", "push", "origin", ":witness/quarantine-1"],
    ["git", "push"],                                     # would push the current branch
    ["git", "branch", "-D", "main"],
    ["git", "-c", "core.hooksPath=.githooks", "rev-parse", "HEAD"],
    ["git", "-c", "alias.x=!rm -rf .", "x"],
    ["git", "-c", "core.sshCommand=evil", "fetch"],
    ["git", "config", "core.hooksPath", "hooks"],
    ["gh", "pr", "merge", "12"],
    ["gh", "repo", "delete", "o/r"],
    ["sudo", "git", "rev-parse", "HEAD"],
])
def test_hard_denials_beat_any_allow_rule(argv):
    decision = check(argv, extra_rules=[ANYTHING])
    assert (decision.allowed, decision.layer) == (False, "hard_deny"), decision


@pytest.mark.parametrize("argv", [
    ["curl", "https://example.com"],                     # unknown program
    [*GIT, "rev-parse", "HEAD", "--output=x"],           # an extra argument
    [*GIT, "rev-parse HEAD"],                            # two arguments as one
    [*GIT, "worktree", "add", "--quiet", "--detach", "/home/me/repo", SHA],
    ["/repo/python", "-m", "pytest", "-p", "evil_plugin", "t.py::test_x"],
    ["/repo/python", "-m", "pytest", "--basetemp=/", "t.py::test_x"],
    ["/repo/python", "-m", "pip", "install", "x"],
    [], ["git\x00", "status"],
])
def test_anything_else_is_denied_by_default(argv):
    decision = check(argv)
    assert not decision.allowed and decision.layer in ("default_deny", "hard_deny")


def test_rules_yaml_can_allow_more_but_starts_empty(rules):
    assert rules.allowlist == []
    status = AllowRule(name="git-status", argv=["git", "status", "--short"])
    assert not check(["git", "status", "--short"]).allowed
    assert check(["git", "status", "--short"], [status]).rule == "git-status"
    assert not check(["git", "status", "--short", "-uall"], [status]).allowed


@pytest.mark.parametrize("rule", [
    {"name": "bad", "argv": ["git", "(unclosed"]},
    {"name": "empty", "argv": []},
    {"name": "bad-rest", "argv": ["git"], "rest": "[z-a]"},
    {"argv": ["git"]},
])
def test_bad_rules_in_rules_yaml_are_refused(rule):
    settings = yaml.safe_load(RULES_FILE.read_text(encoding="utf-8"))
    with pytest.raises(ValidationError):
        Rules.model_validate(settings | {"allowlist": [rule]})


def test_denied_command_never_starts(tmp_path):
    marker = tmp_path / "ran"
    with pytest.raises(CommandDenied) as denied:
        run_process(["python", "-c", f"open({str(marker)!r}, 'w')"], cwd=tmp_path,
                    env={}, timeout_s=5, log=tmp_path / "log")
    assert denied.value.decision.layer == "hard_deny"
    assert not marker.exists() and not (tmp_path / "log").exists()
    with pytest.raises(CommandDenied):
        require_allowed(["git", "status"])


def test_every_process_start_in_witness_goes_through_the_check():
    """Only process.py, worktree.py and pr.py (Step 13) may start processes, and
    every function that does must call require_allowed first."""
    starters = {"Popen", "run", "call", "check_call", "check_output", "system",
                "popen", "execv", "execve", "execvp", "spawnv", "spawnl", "startfile"}
    for source in WITNESS.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for function in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            calls = [n for n in ast.walk(function) if isinstance(n, ast.Call)
                     and isinstance(n.func, ast.Attribute)
                     and isinstance(n.func.value, ast.Name)
                     and n.func.value.id in ("subprocess", "os")
                     and n.func.attr in starters]
            if not calls:
                continue
            assert source.name in ("process.py", "worktree.py", "pr.py"), (source, function.name)
            names = {n.id for n in ast.walk(function) if isinstance(n, ast.Name)}
            assert "require_allowed" in names, (source, function.name)
