"""Save each RunResult as soon as it exists, and replay saved results on request."""

import hashlib
import json
import os
import uuid
import warnings
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from witness.audit import AuditLog
from witness.harness.axes import AxisRun
from witness.harness.budget import Investigation, Runner, StopReason, investigate
from witness.repro import Recipe, render_markdown
from witness.rules import Rules
from witness.schemas import Axis, Contract, FailureRecord, NonEmpty, RunResult

RESULTS_FILE = "run_results.jsonl"
SUMMARY_FILE = "investigation.json"
RECIPE_JSON, RECIPE_MD = "recipe.json", "recipe.md"


class StoreError(RuntimeError):
    """Saved results are missing, damaged or contradictory."""


class InvestigationRecord(Contract):
    """How an investigation ended. Absent if it never finished."""

    failure_id: NonEmpty
    order: list[Axis]
    rules: Rules
    run_ids: list[NonEmpty]
    stop_reason: StopReason
    skipped_axes: list[Axis]
    control_note: str | None = None


def _write_synced(path: Path, mode: str, text: str) -> None:
    with path.open(mode, encoding="utf-8", newline="\n") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())  # reach the disk before the next run starts


def create_run_dir(root: Path) -> Path:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = root / f"{stamp}-{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True)  # fails rather than reuse an existing folder
    return path


def append_result(run_dir: Path, result: RunResult) -> None:
    _write_synced(run_dir / RESULTS_FILE, "a", result.model_dump_json() + "\n")


def load_results(run_dir: Path) -> list[RunResult]:
    path = run_dir / RESULTS_FILE
    *complete, rest = path.read_bytes().split(b"\n")
    if rest:
        warnings.warn(f"ignored a half-written last line in {path}", stacklevel=2)
    results = []
    for number, line in enumerate(complete, start=1):
        try:
            results.append(RunResult.model_validate_json(line))
        except ValueError as error:
            raise StoreError(f"{path} line {number} is damaged: {error}") from error
    if len({result.run_id for result in results}) != len(results):
        raise StoreError(f"{path} contains the same run twice")
    return results


def load_investigation(run_dir: Path) -> InvestigationRecord:
    """Load the summary and check that it matches the saved results."""
    path = run_dir / SUMMARY_FILE
    try:
        record = InvestigationRecord.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as error:
        raise StoreError(f"{path} is missing or damaged: {error}") from error
    if record.run_ids != [result.run_id for result in load_results(run_dir)]:
        raise StoreError(f"{path} does not match the saved results")
    return record


def record_investigation(
    root: Path,
    record: FailureRecord,
    rules: Rules,
    run: Runner,
    order: Sequence[Axis] | None = None,
    run_dir: Path | None = None,
) -> tuple[Path, Investigation]:
    """Investigate in a new folder (or in run_dir, a folder the agent already
    opened), saving every result before the next run."""
    run_dir = run_dir or create_run_dir(root)
    if (run_dir / RESULTS_FILE).exists():
        raise StoreError(f"{run_dir} already holds results")
    failure_id = record.failure_id
    audit = AuditLog(run_dir)  # D59: logged before the first run starts
    audit.record("investigation_start", "witness",
                 f"investigating {record.test_id} at {record.commit}",
                 {"failure_id": failure_id, "repo": record.repo, "commit": record.commit,
                  "last_green_commit": record.last_green_commit,
                  "test_id": record.test_id, "rerun_budget": rules.rerun_budget})

    def run_and_save(setting: AxisRun, attempt: int, commit: str) -> RunResult:
        result = run(setting, attempt, commit)
        if result.failure_id != failure_id:
            raise StoreError(f"result belongs to {result.failure_id}, not {failure_id}")
        append_result(run_dir, result)
        return result

    done = investigate(rules, run_and_save, record, order)
    record = InvestigationRecord(
        failure_id=failure_id,
        order=list(rules.axis_order if order is None else order),
        rules=rules,
        run_ids=[result.run_id for result in done.results],
        stop_reason=done.stop_reason,
        skipped_axes=done.skipped_axes,
        control_note=done.control_note,
    )
    _write_synced(run_dir / SUMMARY_FILE, "x", record.model_dump_json(indent=2) + "\n")
    audit.record("investigation_end", "witness",
                 f"stopped after {len(done.results)} run(s): {done.stop_reason}",
                 {"failure_id": failure_id, "runs": len(done.results),
                  "stop_reason": done.stop_reason, "skipped_axes": list(done.skipped_axes),
                  "control_note": done.control_note})
    return run_dir, done


def write_recipe(run_dir: Path, recipe: Recipe) -> None:
    """Save recipe.md and recipe.json once; an existing recipe is never replaced."""
    _write_synced(run_dir / RECIPE_JSON, "x", recipe.model_dump_json(indent=2) + "\n")
    _write_synced(run_dir / RECIPE_MD, "x", render_markdown(recipe))


def run_key(
    failure_id: str, commit: str, test_id: str, setting: AxisRun, attempt: int
) -> str:
    details = [
        failure_id, commit, test_id, setting.axis, attempt,
        setting.seed, setting.workers, setting.env,
    ]
    return hashlib.sha256(json.dumps(details, sort_keys=True).encode()).hexdigest()


def replay_runner(results: list[RunResult], failure_id: str) -> Runner:
    """A Runner that returns saved results and never runs a test.

    Saved runs may cover two commits: the failing one and the last good one.
    """
    mine = [result for result in results if result.failure_id == failure_id]
    tests = {result.test_id for result in mine}
    if len(tests) != 1:
        raise StoreError(f"{failure_id} needs one test, found {len(tests)}")
    test_id = tests.pop()
    commits = {result.commit for result in mine}

    saved: dict[str, RunResult] = {}
    for result in mine:
        setting = AxisRun(result.axis, result.seed, result.workers, result.env)
        key = run_key(failure_id, result.commit, test_id, setting, result.attempt)
        if key in saved:
            raise StoreError(f"two saved results for {result.axis} #{result.attempt}")
        saved[key] = result

    def run(setting: AxisRun, attempt: int, commit: str) -> RunResult:
        # The caller may give a short commit id; saved results hold full ones.
        full = [c for c in commits if c.startswith(commit)]
        key = run_key(failure_id, full[0], test_id, setting, attempt) if len(full) == 1 else ""
        if key not in saved:
            raise StoreError(f"missing result: {setting.axis} #{attempt} on {commit}")
        return saved[key]

    return run
