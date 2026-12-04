"""Run one test once, in its own worktree, and describe the execution as a RunResult."""

import json
import os
import tempfile
import uuid
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from witness.harness.axes import AxisRun, repeat
from witness.harness.process import run_process
from witness.harness.worktree import open_worktree
from witness.schemas import FailureSignature, Outcome, RunResult, TestId

PROBE_DIR = Path(__file__).parent / "probe"

# Everything else, including API keys and GitHub tokens, is withheld.
INHERITED_ENV = ("PATH", "SYSTEMROOT", "COMSPEC", "PATHEXT", "LANG")

PYTEST_OPTIONS = [
    "-o", "addopts=",           # the harness, not the repo, controls the run
    "-p", "no:rerunfailures",   # a hidden retry would hide a failure
    "-p", "no:flaky",
    "-p", "no:cacheprovider",   # no state carried between runs
    "-p", "witness_probe",
    "--rootdir=.",              # test ids are relative to the repo
]


def check_test_id(repo_dir: Path, test_id: str) -> None:
    """Accept only 'path/inside/repo.py::test'. Raises ValueError otherwise."""
    TypeAdapter(TestId).validate_python(test_id)
    file_part, separator, name = test_id.partition("::")
    target = (repo_dir / file_part).resolve()
    if not separator or not name:
        raise ValueError(f"test_id must name one test: {test_id!r}")
    if not target.is_relative_to(repo_dir.resolve()) or not target.is_file():
        raise ValueError(f"no such test file inside the repo: {file_part!r}")


def build_env(
    temp_dir: Path, tree: Path, repo_dir: Path, setting: AxisRun, test_id: str
) -> dict[str, str]:
    env = {name: os.environ[name] for name in INHERITED_ENV if name in os.environ}
    for name in ("HOME", "USERPROFILE", "TMPDIR", "TEMP", "TMP"):
        env[name] = str(temp_dir)
    env |= setting.env
    # The worktree comes before any editable install of the original repo.
    import_paths = [PROBE_DIR, tree]
    if (tree / "src").is_dir() and not (tree / "src" / "__init__.py").exists():
        import_paths.append(tree / "src")
    env["PYTHONPATH"] = os.pathsep.join(str(path) for path in import_paths)
    env["WITNESS_EXPECTED_ENV"] = json.dumps(setting.env)
    if setting.axis == "shuffled_order":
        env["WITNESS_SHUFFLE"] = "1"
    if setting.axis == "isolation":
        env["WITNESS_TARGET_LAST"] = test_id
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["WITNESS_REPORT"] = str(temp_dir / "report.jsonl")
    env["WITNESS_ORIGINAL_REPO"] = str(repo_dir.resolve())
    return env


def read_reports(path: Path) -> list[dict]:
    if not path.exists():
        return []
    reports = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            reports.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # half-written line: that phase then counts as missing
    return reports


def classify(reports: list[dict], test_id: str, exit_status: int | None) -> Outcome:
    """Decide what happened to the target test. Anything unclear is 'error'."""
    phases: dict[str, set[str]] = {"setup": set(), "call": set(), "teardown": set()}
    for report in reports:
        if report["nodeid"] == test_id:
            phases.setdefault(report["when"], set()).add(report["outcome"])
    seen = set().union(*phases.values())

    if exit_status not in (0, 1):
        return "error"  # interrupted, crashed, usage error, or nothing collected
    if not phases["teardown"] or not seen <= {"passed", "failed", "skipped"}:
        return "error"  # the test did not finish, or a plugin interfered
    if "failed" in phases["call"]:
        return "failed" if exit_status == 1 else "error"
    if "failed" in seen:
        return "error"  # setup or teardown broke; the test body did not fail
    if "passed" in phases["call"]:
        return "passed"
    return "skipped" if "skipped" in seen else "error"


def failure_signature(reports: list[dict], test_id: str) -> FailureSignature | None:
    """The target test's failure details, or None if missing or unreadable."""
    for report in reports:
        if report.get("nodeid") == test_id and "signature" in report:
            try:
                return FailureSignature.model_validate(report["signature"])
            except ValidationError:
                return None
    return None


def import_problem(reports: list[dict]) -> str | None:
    """Explain why the loaded code can't be trusted, or None if it can."""
    checks = [report["foreign"] for report in reports if "foreign" in report]
    if not checks:
        return "pytest ended before the loaded code could be checked"
    foreign = sorted({path for check in checks for path in check})
    if foreign:
        return f"code was loaded from the original repo: {', '.join(foreign[:5])}"
    return None


def setting_problem(
    reports: list[dict], setting: AxisRun, test_id: str
) -> str | None:
    """Explain why the requested change did not happen, or None if it did."""
    if setting.env or setting.axis == "shuffled_order":
        checks = [r["setting_problems"] for r in reports if "setting_problems" in r]
        if not checks:
            return f"the {setting.axis} change could not be checked"
        problems = [problem for check in checks for problem in check]
        if problems:
            return f"the {setting.axis} change failed: {'; '.join(problems)}"
    if setting.axis == "isolation":
        # Every test reports a setup phase, even one that is then skipped.
        started = [r["nodeid"] for r in reports if r.get("when") == "setup"]
        if started and started[-1] != test_id:
            return "the target test did not run last"
    if setting.workers > 1:
        # A worker that crashed never sends its final line.
        seen = {r["worker"] for r in reports if r.get("worker")}
        if len(seen) != setting.workers:
            return f"{len(seen)} of {setting.workers} workers finished"
    return None


def run_single_test(
    *,
    repo_dir: Path,
    python: Path,
    failure_id: str,
    commit: str,
    test_id: str,
    attempt: int,
    setting: AxisRun | None = None,
    timeout_s: float = 60.0,
) -> RunResult:
    """Run test_id once in a new worktree of commit, with one axis changed.

    Some axes also run the rest of its file, but only test_id is judged.

    python is the target repo's Python. RunResult.commit is the full id read
    back from the worktree. Raises ValueError or WorktreeError if no run started.
    """
    setting = setting or repeat()
    with (
        tempfile.TemporaryDirectory(
            prefix="witness-", ignore_cleanup_errors=True
        ) as name,
        open_worktree(repo_dir, commit) as tree,
    ):
        check_test_id(tree.path, test_id)
        temp_dir = Path(name).resolve()
        result = run_process(
            # absolute() keeps a venv's symlink, which resolve() would lose
            [str(python.absolute()), "-m", "pytest", *PYTEST_OPTIONS,
             *setting.pytest_args(test_id)],
            cwd=tree.path,
            env=build_env(temp_dir, tree.path, repo_dir, setting, test_id),
            timeout_s=timeout_s,
            log=temp_dir / "output.log",
        )
        reports = read_reports(temp_dir / "report.jsonl")

    test_reports = [report for report in reports if "nodeid" in report]
    output_tail = result.output_tail
    outcome: Outcome
    if result.timed_out:
        outcome = "timeout"
    elif problem := import_problem(reports) or setting_problem(
        reports, setting, test_id
    ):
        outcome = "error"
        output_tail += f"\n[witness] {problem}"
    else:
        outcome = classify(test_reports, test_id, result.exit_status)
    return RunResult(
        run_id=uuid.uuid4().hex,
        failure_id=failure_id,
        commit=tree.commit,
        test_id=test_id,
        axis=setting.axis,
        attempt=attempt,
        seed=setting.seed,
        workers=setting.workers,
        env=setting.env,
        order=list(dict.fromkeys(report["nodeid"] for report in test_reports)),
        outcome=outcome,
        exit_status=result.exit_status,
        duration_s=result.duration_s,
        output_tail=output_tail,
        failure_signature=(
            failure_signature(test_reports, test_id) if outcome == "failed" else None
        ),
    )
