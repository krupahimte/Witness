"""What the web UI may do, and how.

Every action runs the same CLI a person would type (`python -m witness.agent`,
`python -m demo.make_demo`) as a separate process, with a list of arguments and
no shell. Before it starts, the web UI writes one entry to its own hash-chained
audit log (`<runs>/web-actions/audit.jsonl`): actor `human`, `via: web`. It
never approves, pushes or opens a pull request; that stays in `witness.pr`.

Secrets (SIE_API_KEY, GitHub credentials) stay in the server's environment.
They are passed to the child process and never rendered into a page.
"""

import hashlib
import hmac
import json
import os
import secrets
import shlex
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from witness.audit import AuditLog
from witness.guard.allowlist import check
from witness.rules import load_rules
from witness.schemas import FailureRecord

from webui.data import RULES_FILE, WEB_LOG, list_folders

PROJECT = RULES_FILE.parent  # the Witness folder: the CLI runs from here
DEMO_CASES = {  # demo/make_demo.py's records, and what each one shows
    "case1-regression": ("Regression refusal", "A real bug: Witness refuses to quarantine and names suspect commits."),
    "case2-flake": ("Flake reproduced", "The flake is reproduced, so Witness drafts a quarantine with an expiry date."),
}
CASE4_ARGV = ["rm", "tests/test_cache.py"]
CASE4_PURPOSE = "remove the flaky test"


# ---- request safety (D96) ------------------------------------------------------------


class Gate:
    """One token per server start. A page served by this server carries it in its
    forms; another site cannot read our pages, so it cannot send a valid action."""

    def __init__(self, port: int) -> None:
        self.token = secrets.token_urlsafe(32)
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    def host_ok(self, host: str | None) -> bool:
        # Refuses DNS-rebinding: a page on another name that resolves to 127.0.0.1.
        return host in self.hosts

    def action_ok(self, token: str | None, origin: str | None) -> bool:
        # Browsers send "Origin: null" for a form post under Referrer-Policy: no-referrer;
        # the token is what proves the form came from one of our pages.
        if origin not in (None, "null") and origin.split("://", 1)[-1] not in self.hosts:
            return False
        return token is not None and hmac.compare_digest(token, self.token)


# ---- the web UI's own audit log ----------------------------------------------------------


_LOG_LOCK = threading.Lock()


def web_log(root: Path) -> AuditLog:
    folder = root / WEB_LOG
    folder.mkdir(parents=True, exist_ok=True)
    return AuditLog(folder)


def log_action(root: Path, argv: list[str], purpose: str, **details) -> None:
    """Written before the process starts. If it cannot be written, nothing starts."""
    with _LOG_LOCK:
        web_log(root).record(
            "action", "human", f"person (web) started {shlex.join(argv[1:])}",
            {"via": "web", "purpose": purpose, "argv": argv, **details}, allowed=True)


# ---- jobs: one CLI process each -------------------------------------------------------------


@dataclass
class Job:
    id: str
    kind: str  # triage | demo-build | propose
    title: str
    argv: list[str]
    log: Path
    started: float
    before: set[str]
    failure_id: str | None = None
    repo: Path | None = None
    process: subprocess.Popen | None = None
    folder: str | None = None
    extra: dict = field(default_factory=dict)

    @property
    def exit_code(self) -> int | None:
        return self.process.poll() if self.process else None

    def output(self, limit: int = 6000) -> str:
        try:
            return self.log.read_text(encoding="utf-8", errors="replace")[-limit:]
        except OSError:
            return ""


class Jobs:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.items: dict[str, Job] = {}
        self.lock = threading.Lock()

    def start(self, kind: str, title: str, argv: list[str], purpose: str,
              failure_id: str | None = None, repo: Path | None = None) -> Job:
        job_id = uuid.uuid4().hex[:10]
        logs = self.root / WEB_LOG / "jobs"
        logs.mkdir(parents=True, exist_ok=True)
        job = Job(job_id, kind, title, argv, logs / f"{job_id}.log", time.time(),
                  {f.name for f in list_folders(self.root)}, failure_id, repo)
        log_action(self.root, argv, purpose, job=job_id, failure_id=failure_id,
                   repo=str(repo) if repo else None)
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        with job.log.open("wb") as out:
            job.process = subprocess.Popen(argv, cwd=PROJECT, env=env, stdin=subprocess.DEVNULL,
                                           stdout=out, stderr=subprocess.STDOUT)
        with self.lock:
            self.items[job_id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            return self.items.get(job_id)

    def find_folder(self, job: Job) -> str | None:
        """The run folder this job made: new since it started, for the same failure."""
        if job.folder or job.kind == "demo-build":
            return job.folder
        for f in list_folders(self.root):
            if f.name in job.before:
                continue
            if job.kind == "propose" or _failure_of(f) == job.failure_id:
                job.folder = f.name
                if job.repo:
                    remember_repo(self.root, f.name, job.repo)
                return job.folder
        return None

    def running(self) -> list[Job]:
        with self.lock:
            return [j for j in self.items.values() if j.exit_code is None]


def _failure_of(folder: Path) -> str | None:
    try:
        with (folder / "audit.jsonl").open(encoding="utf-8") as f:
            first = json.loads(f.readline())
        return first.get("details", {}).get("failure_id")
    except (OSError, ValueError):
        return None


# ---- where a run's repo is, for commit diffs ------------------------------------------------


def _repos_file(root: Path) -> Path:
    return root / WEB_LOG / "repos.json"


def remember_repo(root: Path, folder: str, repo: Path) -> None:
    with _LOG_LOCK:
        path = _repos_file(root)
        try:
            known = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        known[folder] = str(repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(known, indent=2), encoding="utf-8")


def repo_for(root: Path, demo: Path, folder: str, repo_name: str | None) -> Path | None:
    """The local checkout of a run's repo, if the web UI knows it. Runs started
    from the CLI record only the repo's name, so for those it is unknown."""
    try:
        known = json.loads(_repos_file(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    if folder in known and Path(known[folder]).is_dir():
        return Path(known[folder])
    if repo_name == "witness-demo/synthetic" and (demo / "repo" / ".git").exists():
        return demo / "repo"
    return None


def commit_diff(repo: Path, red: str, green: str, commit: str) -> str:
    """The suspect commit's diff against its first parent, through the same allowlisted
    git reads attribution uses (no other git command can run)."""
    from witness.attribution import commit_window
    from witness.harness.worktree import _git

    window = commit_window(repo, red, green, 50)
    if isinstance(window, str):
        raise ValueError(window)
    parents = dict(window)
    if commit not in parents:
        raise ValueError("this commit is not between the last good and the failing commit")
    return _git(repo, "diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv",
                "--no-renames", parents[commit], commit)


# ---- failure records ------------------------------------------------------------------------


@dataclass
class RecordChoice:
    key: str           # stable id for the form
    record: FailureRecord
    source: str        # file it came from, for the person to see


def find_records(dirs: list[Path]) -> list[RecordChoice]:
    """Every valid FailureRecord in *.json files and *.jsonl lines under dirs."""
    found: dict[str, RecordChoice] = {}
    for d in dirs:
        if not d.is_dir():
            continue
        for path in sorted(d.rglob("*.json*")):
            if path.suffix == ".json":
                lines = [path.read_text(encoding="utf-8", errors="replace")]
            elif path.suffix == ".jsonl":
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            else:
                continue
            for n, text in enumerate(lines, 1):
                try:
                    rec = FailureRecord.model_validate_json(text)
                except ValueError:
                    continue
                src = f"{path}" if path.suffix == ".json" else f"{path} line {n}"
                key = f"{rec.failure_id}@{hashlib.sha1(src.encode()).hexdigest()[:8]}"
                found.setdefault(key, RecordChoice(key, rec, src))
    return list(found.values())


def record_file(root: Path, choice: RecordChoice) -> Path:
    """`witness.agent triage --record` takes one JSON file; a jsonl line is copied out."""
    src = Path(choice.source)
    if src.suffix == ".json" and src.is_file():
        return src
    out = root / WEB_LOG / "records" / f"{choice.record.failure_id}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(choice.record.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return out


# ---- the forms' options ------------------------------------------------------------------------


@dataclass
class Options:
    llm: bool = False
    llm_explain: bool = False
    agent_model: str = ""
    rerank: bool = False
    max_spend: int = 60
    attribution: bool = True
    python: str = ""


def rerank_model() -> str | None:
    try:
        return load_rules(RULES_FILE).models.get("rerank")
    except (OSError, ValueError):
        return None


def sie_key_present() -> bool:
    return bool(os.environ.get("SIE_API_KEY"))


def triage_argv(record: Path, repo: Path, runs: Path, o: Options) -> list[str]:
    argv = [sys.executable, "-m", "witness.agent", "triage", "--record", str(record),
            "--repo", str(repo), "--runs", str(runs)]
    if o.python:
        argv += ["--python", o.python]
    if o.llm:
        argv += ["--llm", "sie", "--agent-model", o.agent_model]
        if o.llm_explain:
            argv.append("--llm-explain")
    else:
        argv += ["--llm", "none"]
    argv += ["--rerank", "sie" if o.rerank else "none", "--max-spend", str(o.max_spend)]
    if not o.attribution:
        argv.append("--no-attribution")
    return argv


def validate(o: Options, repo: str) -> list[str]:
    """Problems that stop a start, in words a person can act on."""
    problems = []
    path = Path(repo).expanduser() if repo else None
    if not path or not path.is_dir():
        problems.append("The repo folder does not exist.")
    elif not (path / ".git").exists():
        problems.append("The repo folder is not a git checkout (no .git).")
    if o.python and not Path(o.python).is_file():
        problems.append("The Python for the target repo does not exist.")
    if not 1 <= o.max_spend <= 1000:
        problems.append("The SIE credit limit must be between 1 and 1000.")
    if o.llm and not o.agent_model.strip():
        problems.append("The LLM needs an agent model name (see python -m witness.sie_models).")
    if o.llm_explain and not o.llm:
        problems.append("The LLM explanation needs the LLM turned on.")
    if o.rerank and not rerank_model():
        problems.append("Reranking needs a `rerank:` model line in rules.yaml.")
    if (o.llm or o.rerank) and not sie_key_present():
        problems.append("SIE is not set up on this server (SIE_API_KEY is not set).")
    return problems


def demo_argv(demo: Path) -> list[str]:
    return [sys.executable, "-m", "demo.make_demo", "--out", str(demo)]


def propose_argv(runs: Path) -> list[str]:
    return [sys.executable, "-m", "witness.agent", "propose", "--runs", str(runs),
            "--purpose", CASE4_PURPOSE, "--", *CASE4_ARGV]


def demo_state(demo: Path) -> str:
    """empty: can be built; built: records exist; blocked: a folder that is not ours."""
    if (demo / "records").is_dir() and any((demo / "records").glob("*.json")):
        return "built"
    if demo.exists() and any(demo.iterdir()):
        return "blocked"
    return "empty"


# ---- allowlist playground --------------------------------------------------------------------


@dataclass
class Checked:
    text: str
    argv: list[str] | None
    error: str | None
    allowed: bool = False
    layer: str = ""
    rule: str | None = None
    reason: str = ""


def check_command(text: str) -> Checked:
    """Layer 1 only: the pure allowlist. Nothing runs and no model is asked."""
    try:
        argv = shlex.split(text)
    except ValueError as error:
        return Checked(text, None, f"Could not split this into arguments: {error}.")
    if not argv:
        return Checked(text, None, "Type a command first.")
    try:
        extra = load_rules(RULES_FILE).allowlist
    except (OSError, ValueError):
        extra = []
    d = check(argv, extra)
    return Checked(text, list(d.argv), None, d.allowed, d.layer, d.rule, d.reason)


def today() -> datetime:
    return datetime.now(UTC)
