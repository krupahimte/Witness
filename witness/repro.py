"""Reproduction recipes: copy-paste steps that make a failure happen again.

build_recipe is pure (no I/O); store.write_recipe saves the result. A recipe is
for people: Witness never runs recipe text. It holds no output, no error
messages and no paths from this computer (decision D36), because it can end up
in a public pull request.
"""

import re
import shlex
from collections import Counter

from pydantic import Field

from witness.harness.axes import AxisRun
from witness.harness.runner import PYTEST_OPTIONS
from witness.schemas import (
    Axis, Commit, Contract, FailureRecord, NonEmpty, RunResult, TestId, Verdict,
)
from witness.signature import from_record
from witness.verdict import Sorted, setting_key, sort_runs

WORKTREE = "/tmp/witness-repro"
# Witness put the worktree first on the import path; without this an editable
# install of another checkout would be tested instead (decision D40).
IMPORT_PATH = {"PYTHONPATH": ".:src"}
# Axes whose recorded order is replayed exactly (decision D35).
ORDER_AXES = frozenset({"isolation", "shuffled_order"})
_SAFE_TYPE = re.compile(r"^[A-Za-z_][\w.]{0,199}$")


def _recipe_options() -> list[str]:
    """Witness's pytest options without its own probe plugin."""
    options = list(PYTEST_OPTIONS)
    at = options.index("witness_probe")
    del options[at - 1 : at + 1]
    return options


RECIPE_OPTIONS = _recipe_options()


class Step(Contract):
    """One exact setting on one commit, and what happened every time it ran."""

    commit: Commit
    axis: Axis
    env: dict[str, str]
    argv: list[str]            # arguments after "python"
    command: str               # the same, as one quoted shell line
    exact: bool                # False: the order cannot be repeated exactly
    outcomes: dict[str, int]   # passed, failed (matching), failed (different), ...
    run_ids: list[NonEmpty]


class Counts(Contract):
    """Every run of one axis on one commit."""

    commit: Commit
    axis: Axis
    passed: int = 0
    matching: int = 0    # failed the same way as the original
    different: int = 0   # failed some other way
    unclear: int = 0     # failed, but could not be compared
    skipped: int = 0
    error: int = 0
    timeout: int = 0


class Recipe(Contract):
    """Witness-only, not a shared contract."""

    failure_id: NonEmpty
    repo: NonEmpty
    test_id: TestId
    commit: Commit
    last_green_commit: Commit | None
    verdict: Verdict
    original_type: str                    # exception class name, or "not known"
    original_location: str | None         # repo-relative file:line
    control_note: str | None
    steps: list[Step] = Field(default_factory=list)
    counts: list[Counts] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def _safe_type(name: str | None) -> str:
    """Only a plain class name; anything else could carry a message or secret."""
    return name if name and _SAFE_TYPE.match(name) else "not known"


def _failure_kind(result: RunResult, runs: Sorted) -> str:
    if result.outcome != "failed":
        return result.outcome
    if result in runs.matching or result in runs.green_matching:
        return "failed (matching)"
    if result in runs.different:
        return "failed (different)"
    return "failed (not compared)"


def _replay_order(result: RunResult) -> list[str] | None:
    """The recorded order up to the target; later tests cannot affect it."""
    if result.axis not in ORDER_AXES or result.test_id not in result.order:
        return None
    return result.order[: result.order.index(result.test_id) + 1]


def _argv(result: RunResult) -> tuple[list[str], bool]:
    """pytest arguments for this run, and whether they repeat it exactly."""
    order = _replay_order(result)
    if order is not None:
        return ["-m", "pytest", *RECIPE_OPTIONS, "-p", "no:randomly", *order], True
    # Only a single test alone repeats exactly without a recorded order;
    # parallel workers pick tests in no fixed order.
    setting = AxisRun(result.axis, result.seed, result.workers, dict(result.env))
    exact = result.axis in ("repeat", "environment")
    return ["-m", "pytest", *RECIPE_OPTIONS, *setting.pytest_args(result.test_id)], exact


def shell_line(env: dict[str, str], argv: list[str]) -> str:
    assignments = [f"{name}={shlex.quote(value)}" for name, value in env.items()]
    return " ".join([*assignments, "python", *(shlex.quote(arg) for arg in argv)])


def _steps(results: list[RunResult], evidence: list[str], runs: Sorted) -> list[Step]:
    """One step per (commit, exact setting, replayed order), in first-seen order."""
    chosen = [r for r in results if r.run_id in set(evidence)]
    groups: dict[tuple, list[RunResult]] = {}
    for result in chosen:
        order = _replay_order(result)
        key = (result.commit, setting_key(result), tuple(order or ()))
        groups.setdefault(key, []).append(result)
    steps = []
    for group in groups.values():
        first = group[0]
        argv, exact = _argv(first)
        env = IMPORT_PATH | dict(sorted(first.env.items()))
        steps.append(Step(
            commit=first.commit, axis=first.axis, env=env, argv=argv,
            command=shell_line(env, argv), exact=exact,
            outcomes=dict(Counter(_failure_kind(r, runs) for r in group)),
            run_ids=[r.run_id for r in group],
        ))
    return steps


def _counts(results: list[RunResult], runs: Sorted) -> list[Counts]:
    table: dict[tuple[str, str], Counter] = {}
    names = {"failed (matching)": "matching", "failed (different)": "different",
             "failed (not compared)": "unclear"}
    for result in results:
        kind = _failure_kind(result, runs)
        table.setdefault((result.commit, result.axis), Counter())[names.get(kind, kind)] += 1
    return [Counts(commit=commit, axis=axis, **dict(found))
            for (commit, axis), found in table.items()]


def _notes(verdict: Verdict, steps: list[Step]) -> list[str]:
    notes = ["Run each command with the target repo's own Python environment.",
             "Witness never runs this text; it is for people to check its claim."]
    if verdict.verdict in ("unknown", "infra"):
        notes.insert(0, "Nothing here is proven. The steps show what was seen, "
                        "not a confirmed way to reproduce the failure.")
    if any(not step.exact for step in steps):
        notes.append("Steps marked 'not exact' cannot repeat the recorded order: "
                     "parallel workers pick tests in no fixed order.")
    return notes


def build_recipe(
    record: FailureRecord,
    results: list[RunResult],
    verdict: Verdict,
    control_note: str | None = None,
) -> Recipe:
    """Turn a verdict and its runs into a recipe. Raises ValueError on a mismatch."""
    if verdict.failure_id != record.failure_id:
        raise ValueError("the verdict belongs to another failure")
    known = {r.run_id for r in results}
    if missing := [run_id for run_id in verdict.evidence if run_id not in known]:
        raise ValueError(f"evidence runs not given: {missing}")
    runs = sort_runs(record, results)  # also refuses runs of another failure
    original = from_record(record)
    location = (f"{record.stack_frames[-1].file}:{record.stack_frames[-1].line}"
                if record.stack_frames else None)
    steps = _steps(results, verdict.evidence, runs)
    return Recipe(
        failure_id=record.failure_id, repo=record.repo, test_id=record.test_id,
        commit=record.commit, last_green_commit=record.last_green_commit,
        verdict=verdict, original_type=_safe_type(original.error_type),
        # The note may end with git's own error text, which can hold paths.
        original_location=location,
        control_note=control_note.split(":", 1)[0] if control_note else None,
        steps=steps, counts=_counts(results, runs), notes=_notes(verdict, steps),
    )


def _outcome_text(outcomes: dict[str, int]) -> str:
    total = sum(outcomes.values())
    return ", ".join(f"{kind} {n} of {total}" for kind, n in outcomes.items())


def render_markdown(recipe: Recipe) -> str:
    v = recipe.verdict
    lines = [
        f"# Reproduction recipe: {recipe.failure_id}",
        "",
        f"- **Test:** `{recipe.test_id}`",
        f"- **Repo:** `{recipe.repo}`",
        f"- **Failing commit:** `{recipe.commit}`",
        f"- **Last good commit:** `{recipe.last_green_commit or 'not known'}`",
        f"- **Verdict:** {v.verdict} (action: {v.action})",
        f"- **On the failing commit:** {v.pass_count} passed, "
        f"{v.fail_count} failed the same way as the original",
    ]
    if v.missing_evidence:
        lines.append(f"- **Missing evidence:** {v.missing_evidence}")
    if recipe.control_note:
        lines.append(f"- **Last good commit check:** {recipe.control_note}")
    where = f" at `{recipe.original_location}`" if recipe.original_location else ""
    lines += ["", "## Original failure", "", f"`{recipe.original_type}`{where}", ""]
    lines += ["## Notes", "", *(f"- {note}" for note in recipe.notes), ""]
    lines += ["## Steps", ""]
    if not recipe.steps:
        lines += ["No run gives evidence, so there is nothing to reproduce.", ""]
    for number, step in enumerate(recipe.steps, start=1):
        exact = "" if step.exact else " (not exact)"
        lines += [
            f"### Step {number}: {step.axis}{exact} on `{step.commit[:12]}`",
            "",
            f"Seen: {_outcome_text(step.outcomes)}. Runs: {', '.join(step.run_ids)}",
            "",
            "```bash",
            f"git worktree add --detach {WORKTREE} {shlex.quote(step.commit)}",
            f"cd {WORKTREE}",
            step.command,
            f"cd - && git worktree remove --force {WORKTREE}",
            "```",
            "",
        ]
    lines += [
        "## Rerun counts",
        "",
        "| Commit | Axis | Passed | Failed (same) | Failed (different) "
        "| Failed (not compared) | Skipped | Error | Timeout |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c in recipe.counts:
        lines.append(
            f"| `{c.commit[:12]}` | {c.axis} | {c.passed} | {c.matching} | "
            f"{c.different} | {c.unclear} | {c.skipped} | {c.error} | {c.timeout} |"
        )
    return "\n".join(lines) + "\n"
