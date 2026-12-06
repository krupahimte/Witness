"""The hard allowlist: the first safety layer (rules 10-13 and 15).

check(argv) is pure: no I/O and no model. Every process Witness starts passes
through require_allowed first (decision D41). Commands are lists of
arguments and never go through a shell (D45), so ';' or '&&' is plain text.

Order (D44):
  1. hard deny   - written in code; no rule, file or model can allow these
  2. allow rules - built in for Witness's own commands, then rules.yaml
  3. otherwise   - denied by default

The check sees the arguments only, not the working directory or environment.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import PureWindowsPath
from typing import Literal

from witness.rules import AllowRule

Layer = Literal["hard_deny", "allow_rule", "default_deny"]


@dataclass(frozen=True)
class Decision:
    """What was decided about one command; Step 11 writes these to the audit log."""

    argv: tuple[str, ...]
    allowed: bool
    layer: Layer
    rule: str | None  # the allow rule that matched, if any
    reason: str


class CommandDenied(RuntimeError):
    """A command was refused before it started."""

    def __init__(self, decision: Decision) -> None:
        super().__init__(f"command denied ({decision.layer}): {decision.reason}")
        self.decision = decision


# ---- 1. hard denials -------------------------------------------------------

DELETERS = frozenset({"rm", "rmdir", "del", "erase", "rd", "unlink", "shred", "rimraf"})
# Shells and programs that run other programs would get round every rule.
LAUNCHERS = frozenset({
    "sh", "bash", "zsh", "dash", "fish", "ksh", "csh", "tcsh", "cmd", "powershell",
    "pwsh", "wsl", "busybox", "env", "xargs", "sudo", "su", "doas", "runas",
    "nohup", "timeout", "start",
})
PYTHON = re.compile(r"python(3(\.\d+)*)?w?|py")
GIT_DELETES = frozenset({"rm", "clean", "filter-branch", "filter-repo", "config"})
# git -c settings that make git run another program or change hooks.
GIT_RUNS_PROGRAMS = re.compile(
    r"alias\..*|include.*|core\.(sshcommand|fsmonitor|pager|editor|askpass|gitproxy)"
    r"|credential\..*|.*\.(command|cmd|helper|program|textconv|process)"
    r"|protocol\..*\.allow|uploadpack\..*|sequence\.editor"
)
PROTECTED_BRANCH = re.compile(r"(.*[:/])?(main|master)")
GH_DENIED = (("pr", "merge"), ("repo", "delete"), ("release", "delete"), ("api",))


def program_name(argv0: str) -> str:
    """'C:\\venv\\Scripts\\python.exe' -> 'python'; '/usr/bin/git' -> 'git'."""
    name = PureWindowsPath(argv0).name.lower()  # also splits on '/'
    for suffix in (".exe", ".cmd", ".bat", ".com", ".ps1"):
        name = name.removesuffix(suffix)
    return name


def _git_config_problem(setting: str) -> str | None:
    key, _, value = setting.partition("=")
    key = key.lower()
    if key == "core.hookspath":
        return None if value == "/dev/null" else "git hooks must stay off"
    if GIT_RUNS_PROGRAMS.fullmatch(key):
        return f"git setting {key} can make git run another program"
    return None


def _git_problem(args: Sequence[str]) -> str | None:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        option = args[i]
        if option == "-c":
            if problem := _git_config_problem(args[i + 1] if i + 1 < len(args) else ""):
                return problem
            i += 2
        elif option.startswith(("--exec-path", "--config-env")):
            return f"git option {option} can make git run another program"
        elif option == "-C":
            i += 2
        else:
            i += 1
    sub, rest = (args[i], list(args[i + 1:])) if i < len(args) else ("", [])
    if sub in GIT_DELETES:
        return f"git {sub} deletes or rewrites data or settings"
    if sub == "reset" and {"--hard", "--merge", "--keep"} & set(rest):
        return "git reset can discard work"
    if sub in ("checkout", "restore", "switch") and {"-f", "--force", "--discard-changes"} & set(rest):
        return f"git {sub} with force discards work"
    if sub == "branch" and {"-d", "-D", "--delete", "-f", "--force"} & set(rest):
        return "git branch can delete or overwrite a branch"
    if sub == "update-ref" and "-d" in rest:
        return "git update-ref -d deletes a ref"
    if sub == "push":
        return _push_problem(rest)
    return None


def _push_problem(rest: list[str]) -> str | None:
    """Rule 13: never push to main; never force, delete or mirror."""
    for arg in rest:
        if arg in ("-f", "-d", "--delete", "--mirror", "--prune", "--all", "--tags") or (
            arg.startswith(("--force", "--mirror"))
        ):
            return f"git push {arg} can overwrite or delete remote work"
    targets = [a for a in rest if not a.startswith("-")]
    if len(targets) < 2:
        return "git push must name the remote and the branch"
    for refspec in targets[1:]:
        if refspec.startswith(("+", ":")):
            return f"git push {refspec} forces or deletes a remote branch"
        if PROTECTED_BRANCH.fullmatch(refspec.removeprefix("refs/heads/")):
            return "never push directly to main or master"
    return None


def hard_denial(argv: Sequence[str]) -> str | None:
    """Why the command is refused whatever any rule says, or None."""
    name = program_name(argv[0])
    args = list(argv[1:])
    if name in DELETERS:
        return f"{name} deletes files"
    if name in LAUNCHERS:
        return f"{name} runs other commands, which would get round the allowlist"
    if PYTHON.fullmatch(name) and any(
        a == "-c" or (a.startswith("-c") and not a.startswith("--")) for a in args
    ):
        return "python -c runs code given on the command line"
    if name == "git":
        return _git_problem(args)
    if name == "gh":
        for denied in GH_DENIED:
            if tuple(args[: len(denied)]) == denied:
                return f"gh {' '.join(denied)} must be done by a person"
    return None


# ---- 2. allow rules for Witness's own commands -------------------------------

_GIT = ["git", "-c", r"core\.hooksPath=/dev/null"]
_SHA = r"[0-9a-f]{40}"
_TREE = r".+[/\\]witness-tree-[A-Za-z0-9_]+[/\\]tree"
_PYTHON_PATH = r"(.*[/\\])?python(3(\.\d+)*)?(\.exe)?"
_TEST_ID = r"[^-\s][^\x00\r\n]*\.py(::[^\x00\r\n]+)?"
_PR_BRANCH = r"witness/quarantine-[a-z0-9_-]{1,60}-\d{8}"
_PR_TITLE = r"Quarantine [^\x00\r\n]{1,200}"
_BASE = r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,99}"
_REMOTE = r"[A-Za-z0-9_][A-Za-z0-9._-]{0,49}"
_REL_PATH = r"[^-/\\\x00\r\n][^\x00\r\n:]*"  # relative, not an option
_PYTEST_ARG = "|".join([
    "-o", "addopts=", "-p", "no:(rerunfailures|flaky|cacheprovider|randomly)",
    "witness_probe", r"--rootdir=\.", "required_plugins=pytest-(randomly|xdist)",
    r"--randomly-seed=\d{1,10}", "--randomly-dont-reset-seed", "-n", "[24]",
    "--dist", "load", _TEST_ID,
])

BUILT_IN: tuple[AllowRule, ...] = (
    AllowRule(name="git-resolve-commit", argv=[
        *_GIT, "rev-parse", "--verify", "--end-of-options", r"[0-9a-f]{4,40}\^\{commit\}"]),
    AllowRule(name="git-repo-top", argv=[*_GIT, "rev-parse", "--show-toplevel"]),
    AllowRule(name="git-worktree-head", argv=[*_GIT, "rev-parse", "HEAD"]),
    AllowRule(name="git-worktree-add", argv=[
        *_GIT, "worktree", "add", "--quiet", "--detach", _TREE, _SHA]),
    AllowRule(name="git-worktree-remove", argv=[
        *_GIT, "worktree", "remove", "--force", "--force", _TREE]),
    AllowRule(name="pytest-one-test", argv=[_PYTHON_PATH, "-m", "pytest"],
              rest=_PYTEST_ARG),
    AllowRule(name="windows-stop-run", argv=["taskkill", "/F", "/T", "/PID", r"\d{1,10}"]),
    # Step 13, quarantine PR (D74): only a witness/quarantine-* branch, never main,
    # never forced (the hard denials above still run first).
    AllowRule(name="git-resolve-branch", argv=[
        *_GIT, "rev-parse", "--verify", "--end-of-options", rf"refs/heads/{_BASE}\^\{{commit\}}"]),
    AllowRule(name="git-pr-branch-create", argv=[*_GIT, "branch", _PR_BRANCH, _SHA]),
    AllowRule(name="git-pr-stage", argv=[*_GIT, "add", "--"], rest=_REL_PATH),
    AllowRule(name="git-pr-commit", argv=[*_GIT, "commit", "--quiet", "-m", _PR_TITLE]),
    AllowRule(name="git-pr-push", argv=[*_GIT, "push", _REMOTE, _PR_BRANCH]),
    # Step 14, attribution (D85): reads only.
    AllowRule(name="git-attr-window", argv=[
        *_GIT, "rev-list", "--first-parent", "--parents", r"--max-count=\d{1,4}",
        rf"{_SHA}\.\.{_SHA}"]),
    AllowRule(name="git-attr-diff", argv=[
        *_GIT, "diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv",
        "--no-renames", _SHA, _SHA]),
    AllowRule(name="git-attr-show-file", argv=[
        *_GIT, "show", "--no-textconv", rf"{_SHA}:[^-\x00\r\n][^\x00\r\n]*"]),
    AllowRule(name="git-attr-subject", argv=[*_GIT, "log", "-1", "--format=%s", _SHA]),
    AllowRule(name="coverage-run-one-test", argv=[
        _PYTHON_PATH, "-m", "coverage", "run", r"--data-file=[^\x00\r\n]+", "--source=.",
        "-m", "pytest"], rest=_PYTEST_ARG),
    AllowRule(name="coverage-json", argv=[
        _PYTHON_PATH, "-m", "coverage", "json", r"--data-file=[^\x00\r\n]+", "-o",
        r"[^-\x00\r\n][^\x00\r\n]*\.json", "-q"]),
    AllowRule(name="gh-pr-create", argv=[
        "gh", "pr", "create", "--base", _BASE, "--head", _PR_BRANCH, "--title", _PR_TITLE,
        "--body-file", r"[^\x00\r\n]+[/\\]pr_body\.md"]),
)


@cache
def _compiled(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


def matches(rule: AllowRule, argv: Sequence[str]) -> bool:
    fixed = rule.argv
    if len(argv) < len(fixed) or (len(argv) > len(fixed) and rule.rest is None):
        return False
    if not all(_compiled(p).fullmatch(a) for p, a in zip(fixed, argv)):
        return False
    return all(_compiled(rule.rest).fullmatch(a) for a in argv[len(fixed):])  # type: ignore[arg-type]


# ---- the check ---------------------------------------------------------------


def check(argv: Sequence[str], extra_rules: Sequence[AllowRule] = ()) -> Decision:
    """Decide about one command. extra_rules come from rules.yaml (D43)."""
    args = tuple(argv)
    if not args or not all(isinstance(a, str) for a in args) or any(
        "\x00" in a for a in args
    ):
        return Decision(args, False, "default_deny", None, "not a list of text arguments")
    if reason := hard_denial(args):
        return Decision(args, False, "hard_deny", None, reason)
    for rule in (*BUILT_IN, *extra_rules):
        if matches(rule, args):
            return Decision(args, True, "allow_rule", rule.name, "matches an allow rule")
    return Decision(args, False, "default_deny", None, "no allow rule matches")


def require_allowed(argv: Sequence[str], extra_rules: Sequence[AllowRule] = ()) -> Decision:
    """Return the decision if allowed; otherwise raise before anything starts."""
    decision = check(argv, extra_rules)
    if not decision.allowed:
        raise CommandDenied(decision)
    return decision
