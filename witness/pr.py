"""Step 13: the quarantine PR, in two stages with a person in between.

D73  prepare (local only): checks the run (audit chain intact, a flake
     proposal with evidence, expiry not passed, recipe present), then in a
     throwaway worktree adds the marker, the plugin and the conftest line (D72),
     runs the quarantined test once to see the hook work, commits, and only
     then creates the branch witness/quarantine-<test>-<date>. Writes
     pr_body.md and pr.json. Nothing leaves the machine; the developer's
     checkout is never touched.
     approve (externally visible): the PR title and body pass both Qwen3Guard
     checks, a person types the test's name, a human_approval entry is
     written, then the branch is pushed and `gh pr create` opens the PR.
D74  Every command passes the allowlist and is logged before it runs. The
     two that leave the machine (push, gh) also pass Qwen3Guard.
D75  approve needs a guard model; with none it refuses before asking anyone.
D76  The owner and the issue come from the person (--owner, --issue), never
     from Witness.
D77  One PR per proposal: pr.json, approval.json and pr_created.json are
     written once ("x" mode), and an existing branch is never overwritten.
     An approve that stopped halfway is not retried automatically.

  python -m witness.pr prepare --run runs/<ts> --repo PATH --owner @me --issue "#12"
  python -m witness.pr approve --run runs/<ts> --repo PATH --guard sie
"""

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from witness.agent import PROPOSAL_FILE, TRIAGE_FILE, NoGuard, TriageReport
from witness.audit import (
    AuditError, AuditLog, audited_text, load_audit, require_audited_action,
)
from witness.guard.allowlist import check, require_allowed
from witness.guard.model_gate import MAX_CHARS, ActionDecision, ActionDenied, GuardModel
from witness.harness.store import RECIPE_JSON, RECIPE_MD, _write_synced
from witness.harness.worktree import WorktreeError, open_worktree
from witness.quarantine_edit import (
    PLUGIN_FILE, SAFE_TEXT, EditError, add_marker, add_plugin_line, plugin_file, split_test_id,
)
from witness.repro import Recipe
from witness.schemas import Contract, NonEmpty

PR_FILE, BODY_FILE = "pr.json", "pr_body.md"
APPROVAL_FILE, CREATED_FILE = "approval.json", "pr_created.json"
GIT = ["git", "-c", "core.hooksPath=/dev/null"]
CMD_TIMEOUT_S, TEST_TIMEOUT_S = 120, 600
BODY_PURPOSE = "Publish a pull request that quarantines one flaky test."

Run = Callable[..., str]  # (argv, cwd, timeout=...) -> stdout


class PRError(RuntimeError):
    """The PR was not prepared or not published; nothing more was done."""


class PreparedPR(Contract):
    """pr.json: what prepare made and the person reviews."""

    failure_id: NonEmpty
    test_id: NonEmpty
    function: NonEmpty
    branch: NonEmpty
    base: NonEmpty
    base_commit: NonEmpty
    commit: NonEmpty
    files: list[str]
    until: NonEmpty
    owner: NonEmpty
    issue: NonEmpty
    title: NonEmpty
    hook_check: NonEmpty  # the pytest summary of the one check run


def run_command(argv: list[str], cwd: Path, timeout: int = CMD_TIMEOUT_S) -> str:
    """Run one command; stdout, or PRError if it fails. Checked again here (D41)."""
    require_allowed(argv)
    env ={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        done = subprocess.run(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, encoding="utf-8", errors="replace",
                              timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PRError(f"{argv[0]} did not run: {error}") from error
    if done.returncode != 0:
        tail = (done.stdout + done.stderr).strip()[-1500:]
        raise PRError(f"{argv[0]} failed (exit {done.returncode}): {tail}")
    return done.stdout


def _local(log: AuditLog, run: Run, argv: list[str], cwd: Path, purpose: str,
           **options: Any) -> str:
    """A local command Witness builds itself: allowlist, then log, then run."""
    first = check(argv)
    log.record_action(ActionDecision(first.argv, first.allowed, first, None, first.reason),
                      purpose, "witness")
    if not first.allowed:
        raise PRError(f"command denied: {first.reason}")
    return run(argv, cwd, **options)


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "-", name.lower())[:60]


# ---- prepare ----------------------------------------------------------------------


def _checked_run(run_dir: Path, today: date) -> tuple[TriageReport, Recipe]:
    entries = load_audit(run_dir)  # AuditError if damaged
    if not any(e.kind == "proposal" and e.details.get("document") == PROPOSAL_FILE
               for e in entries):
        raise PRError("the audit log has no quarantine proposal")
    report = TriageReport.model_validate_json((run_dir / TRIAGE_FILE).read_text("utf-8"))
    v = report.verdict
    if (report.outcome != "quarantine_proposal" or v is None or v.verdict != "flake"
            or v.action != "quarantine_pr" or not v.evidence):
        raise PRError("only a flake with evidence can be quarantined")
    if report.expires is None or date.fromisoformat(report.expires) < today:
        raise PRError(f"the proposal's expiry {report.expires} has passed; triage again")
    recipe = Recipe.model_validate_json((run_dir / RECIPE_JSON).read_text("utf-8"))
    if recipe.test_id != report.test_id or recipe.verdict != v:
        raise PRError(f"recipe.json does not match {TRIAGE_FILE}")
    return report, recipe


def pr_body(prepared: PreparedPR, report: TriageReport, recipe_md: str, run_name: str) -> str:
    v = report.verdict
    assert v is not None
    return "\n".join([
        f"Quarantines `{prepared.test_id}` until **{prepared.until}**.",
        "",
        "Opened by Witness after a person approved it. Witness never merges; "
        "please review the evidence below.",
        "",
        f"- **Verdict:** flake, reproduced: {v.fail_count} runs failed the same way as the "
        f"original and {v.pass_count} passed, on the failing commit",
        f"- **Evidence runs:** {', '.join(v.evidence)}",
        f"- **Expires:** {prepared.until}. From the next day the test counts again and "
        "a failure breaks the build.",
        f"- **Owner:** {prepared.owner}",
        f"- **Issue:** {prepared.issue}",
        f"- **Witness run:** `{run_name}` (audit log `audit.jsonl`)",
        "",
        "Changes: the marker on the test, `witness_quarantine.py` (the pytest hook) and "
        "one line in the root `conftest.py`.",
        f"Hook checked once before this PR: `{prepared.hook_check}`",
        "",
        "<details><summary>Reproduction recipe</summary>",
        "",
        recipe_md.strip(),
        "",
        "</details>",
        "",
    ])


def prepare(run_dir: Path, repo: Path, owner: str, issue: str, base: str = "main",
            python: Path | None = Path(sys.executable), today: date | None = None,
            run: Run = run_command) -> PreparedPR:
    today = today or datetime.now(UTC).date()
    log = AuditLog(run_dir)
    if (run_dir / PR_FILE).exists():
        raise PRError(f"a PR was already prepared for this run ({PR_FILE}); D77")
    for label, value in (("owner", owner), ("issue", issue)):
        if not SAFE_TEXT.fullmatch(value):
            raise PRError(f"--{label} must be plain text without quotes, 1-200 characters")
    report, recipe = _checked_run(run_dir, today)
    assert report.expires is not None
    path, _, function, _ = split_test_id(report.test_id)
    branch = f"witness/quarantine-{_slug(function)}-{today:%Y%m%d}"
    title = f"Quarantine {report.test_id} until {report.expires}"
    why = f"prepare quarantine PR for {report.test_id}"

    base_commit = _local(log, run, [*GIT, "rev-parse", "--verify", "--end-of-options",
                                    f"refs/heads/{base}^{{commit}}"], repo, why).strip()
    try:
        with open_worktree(repo, base_commit) as tree:
            changes: dict[str, str] = {}
            test_file = tree.path / path
            if not test_file.is_file():
                raise PRError(f"{path} is not in {base} at {base_commit[:12]}")
            changes[path] = add_marker(test_file.read_text("utf-8"), report.test_id,
                                       report.expires, issue)
            conftest = tree.path / "conftest.py"
            new_conftest = add_plugin_line(conftest.read_text("utf-8") if conftest.exists() else None)
            if new_conftest is not None:
                changes["conftest.py"] = new_conftest
            plugin = tree.path / PLUGIN_FILE
            new_plugin = plugin_file(plugin.read_text("utf-8") if plugin.exists() else None)
            if new_plugin is not None:
                changes[PLUGIN_FILE] = new_plugin
            for name, text in changes.items():
                with (tree.path / name).open("w", encoding="utf-8", newline="") as file:
                    file.write(text)
            hook_check = "not run (no --python)"
            if python is not None:
                out = _local(log, run, [str(python), "-m", "pytest", "-p", "no:cacheprovider",
                                        "-p", "no:randomly", "-o", "addopts=", "--rootdir=.",
                                        report.test_id], tree.path, why, timeout=TEST_TIMEOUT_S)
                summary = out.strip().splitlines()[-1] if out.strip() else ""
                if not re.search(r"\b1 (xfailed|xpassed)\b", summary):
                    raise PRError(f"the quarantined test did not run as quarantined: {summary!r}")
                hook_check = summary.strip("= ")
            _local(log, run, [*GIT, "add", "--", *sorted(changes)], tree.path, why)
            _local(log, run, [*GIT, "commit", "--quiet", "-m", title], tree.path, why)
            commit = _local(log, run, [*GIT, "rev-parse", "HEAD"], tree.path, why).strip()
            _local(log, run, [*GIT, "branch", branch, commit], repo, why)
    except (EditError, WorktreeError) as error:
        raise PRError(str(error)) from error

    prepared = PreparedPR(
        failure_id=report.failure_id, test_id=report.test_id, function=function,
        branch=branch, base=base, base_commit=base_commit, commit=commit,
        files=sorted(changes), until=report.expires, owner=owner, issue=issue, title=title,
        hook_check=hook_check)
    body = pr_body(prepared, report, (run_dir / RECIPE_MD).read_text("utf-8"), run_dir.name)
    _write_synced(run_dir / BODY_FILE, "x", body)
    _write_synced(run_dir / PR_FILE, "x", prepared.model_dump_json(indent=2) + "\n")
    log.record("proposal", "witness",
               f"prepared branch {branch} at {commit[:12]} (local only; waiting for a person)",
               {"document": BODY_FILE, "branch": branch, "commit": commit,
                "files": sorted(changes), "until": report.expires, "owner": owner,
                "issue": issue, "hook_check": hook_check})
    return prepared


# ---- approve ----------------------------------------------------------------------


def _chunks(text: str, size: int = MAX_CHARS - 100) -> list[str]:
    """Split by lines into pieces the guard accepts (it denies longer text)."""
    pieces, piece = [], ""
    for line in text.splitlines(keepends=True):
        while line:
            if len(piece) + len(line) <= size:
                piece, line = piece + line, ""
            elif piece:
                pieces.append(piece)
                piece = ""
            else:  # one line longer than size
                pieces.append(line[:size])
                line = line[size:]
    pieces.append(piece)
    return [p for p in pieces if p.strip()]


def approve(run_dir: Path, repo: Path, guard: GuardModel, ask: Callable[[str], str] = input,
            remote: str = "origin", run: Run = run_command,
            show: Callable[[str], None] = print) -> str:
    if isinstance(guard, NoGuard):
        raise PRError("approve needs a guard model (--guard sie); D75")
    log = AuditLog(run_dir)
    if not (run_dir / PR_FILE).exists():
        raise PRError(f"nothing prepared in {run_dir}; run prepare first")
    for done in (CREATED_FILE, APPROVAL_FILE):
        if (run_dir / done).exists():
            raise PRError(f"{done} exists: this PR was already approved (D77). If it stopped "
                          "halfway, check the remote and the audit log, and finish by hand.")
    prepared = PreparedPR.model_validate_json((run_dir / PR_FILE).read_text("utf-8"))
    why = f"publish quarantine PR for {prepared.test_id}"
    now = _local(log, run, [*GIT, "rev-parse", "--verify", "--end-of-options",
                            f"refs/heads/{prepared.branch}^{{commit}}"], repo, why).strip()
    if now != prepared.commit:
        raise PRError(f"{prepared.branch} moved since it was prepared ({now[:12]}, "
                      f"prepared {prepared.commit[:12]}); prepare a new run")
    body_path = run_dir / BODY_FILE
    body = body_path.read_text("utf-8")
    for piece in _chunks(f"{prepared.title}\n\n{body}"):
        text = audited_text(log, BODY_PURPOSE, piece, guard)
        if not text.allowed:
            raise PRError(f"the PR text was refused: {text.reason}")

    show(f"\nAbout to PUBLISH to {remote}: branch {prepared.branch} ({prepared.commit[:12]})"
         f"\n  title: {prepared.title}\n  files: {', '.join(prepared.files)}"
         f"\n  body:  {body_path}\n  owner {prepared.owner}, issue {prepared.issue}, "
         f"until {prepared.until}")
    answer = ask(f"Type the test name ({prepared.function}) to approve, anything else to stop: ")
    approved = answer.strip() == prepared.function
    log.record("human_approval", "human",
               f"{'APPROVED' if approved else 'NOT approved'} publishing {prepared.branch}",
               {"branch": prepared.branch, "commit": prepared.commit, "answer": answer[:200]},
               approved)
    if not approved:
        raise PRError("not approved; nothing was published")
    _write_synced(run_dir / APPROVAL_FILE, "x",
                  json.dumps({"branch": prepared.branch, "commit": prepared.commit}) + "\n")

    try:
        push = [*GIT, "push", remote, prepared.branch]
        require_audited_action(log, push, why, guard, actor="witness")
        run(push, repo)
        create = ["gh", "pr", "create", "--base", prepared.base, "--head", prepared.branch,
                  "--title", prepared.title, "--body-file", str(body_path.resolve())]
        require_audited_action(log, create, why, guard, actor="witness")
        out = run(create, repo).strip()
    except ActionDenied as error:
        raise PRError(str(error)) from error
    url = out.splitlines()[-1] if out else "(gh printed no URL)"
    _write_synced(run_dir / CREATED_FILE, "x",
                  json.dumps({"url": url, "branch": prepared.branch}) + "\n")
    log.record("pr_created", "witness", f"opened {url} for {prepared.test_id}",
               {"url": url, "branch": prepared.branch, "commit": prepared.commit})
    return url


# ---- command line --------------------------------------------------------------------


def main(argv: list[str] | None = None, guard: GuardModel | None = None,
         ask: Callable[[str], str] = input, run: Run = run_command) -> int:
    parser = argparse.ArgumentParser(prog="python -m witness.pr")
    sub = parser.add_subparsers(dest="command", required=True)
    pre = sub.add_parser("prepare", help="make the branch locally; nothing is published")
    pre.add_argument("--owner", required=True)
    pre.add_argument("--issue", required=True)
    pre.add_argument("--base", default="main", help="the branch the PR targets")
    pre.add_argument("--python", type=Path, default=Path(sys.executable),
                     help="the target repo's Python, to check the hook once")
    app = sub.add_parser("approve", help="a person approves; then push and open the PR")
    app.add_argument("--remote", default="origin")
    app.add_argument("--guard", choices=["none", "sie"], default="none")
    app.add_argument("--max-spend", type=int, default=20)
    for each in (pre, app):
        each.add_argument("--run", type=Path, required=True, help="the triage run folder")
        each.add_argument("--repo", type=Path, required=True)
    options = parser.parse_args(argv)
    try:
        if options.command == "prepare":
            prepared = prepare(options.run, options.repo, options.owner, options.issue,
                               options.base, options.python, run=run)
            print(f"prepared {prepared.branch} at {prepared.commit[:12]}: {prepared.hook_check}"
                  f"\nreview: git show {prepared.branch}   and   {options.run / BODY_FILE}"
                  f"\nnothing was published; to publish, a person runs approve")
            return 0
        if guard is None:
            if options.guard == "sie":
                from witness.guard.sie_guard import SieGuard
                from witness.sie_chat import CreditBudget
                from sie_sdk import SIEClient  # needs SIE_API_KEY
                guard = SieGuard(SIEClient(), budget=CreditBudget(options.max_spend))
            else:
                guard = NoGuard()
        url = approve(options.run, options.repo, guard, ask, options.remote, run=run)
        print(f"opened {url}")
        return 0
    except (PRError, AuditError, OSError, ValueError) as error:  # ValueError: bad JSON
        print(f"STOPPED: {type(error).__name__}: {error}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
