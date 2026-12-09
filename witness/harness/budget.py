"""Choose which runs to do, and when to stop. Verdicts come from witness.verdict.

Order of work (decisions D30-D34):
  - axes run in order; a matching failure under a shuffle seed or worker
    count is repeated once under exactly the same setting
  - when every run alone failed the same way, the test runs on the last good
    commit, then the whole-file runs come next
  - once the failing commit shows a flake, the proving setting runs on the
    last good commit until the same failure appears there (D47, D48)
  - it stops as soon as more runs cannot change the answer
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from witness.harness.axes import (
    TIMEZONES, AxisRun, environment, isolation, parallel, repeat, shuffled,
)
from witness.harness.worktree import WorktreeError
from witness.rules import Rules
from witness.schemas import Axis, FailureRecord, RunResult
from witness.verdict import (
    answer_is_final, failing_commit_proof, setting_key, sort_runs, verdict,
)

BROKEN_LIMIT = 2  # errors or timeouts in a row before an axis is skipped
CONFIRMED_AXES = frozenset({"shuffled_order", "xdist"})

# Runs one setting on one commit; the number is the attempt within that
# axis on that commit, from 1.
Runner = Callable[[AxisRun, int, str], RunResult]
StopReason = Literal["enough_evidence", "answer_certain", "budget_used", "plan_finished"]


@dataclass(frozen=True)
class Investigation:
    results: list[RunResult]
    stop_reason: StopReason
    skipped_axes: list[Axis]
    control_note: str | None = None  # why the last good commit was not checked


def fresh_setting(axis: Axis, index: int) -> AxisRun:
    """The index-th new setting of an axis (from 1). Fixed, so plans repeat."""
    match axis:
        case "repeat":
            return repeat()
        case "environment":
            return environment(TIMEZONES[(index - 1) % len(TIMEZONES)])
        case "isolation":
            return isolation()
        case "shuffled_order":
            return shuffled(seed=index)
        case "xdist":
            return parallel(2 if index % 2 else 4)


def _setting_of(result: RunResult) -> AxisRun:
    return AxisRun(result.axis, result.seed, result.workers, result.env)


def next_setting(axis: Axis, earlier: list[RunResult], matching_ids: set[str]) -> AxisRun:
    """Repeat a setting whose only run so far failed the matching way (D33)."""
    if axis in CONFIRMED_AXES and earlier:
        last = earlier[-1]
        tried = sum(1 for r in earlier if setting_key(r) == setting_key(last))
        if last.run_id in matching_ids and tried == 1:
            return _setting_of(last)
    used = {setting_key(r) for r in earlier}
    return fresh_setting(axis, len(used) + 1)


def investigate(
    rules: Rules,
    run: Runner,
    record: FailureRecord,
    order: Sequence[Axis] | None = None,
) -> Investigation:
    """Run until the answer is settled or nothing is left to try.

    order may come from the LLM. It can only rearrange the axes: the number of
    runs always comes from rules.
    """
    order = list(rules.axis_order if order is None else order)
    if sorted(order) != sorted(rules.axis_order):
        raise ValueError("order must list each axis exactly once")

    results: list[RunResult] = []
    skipped: list[Axis] = []
    note: str | None = None
    checked_green = False

    def stop(reason: StopReason) -> Investigation:
        return Investigation(results, reason, skipped, note)

    def check_now() -> StopReason | None:
        if results and answer_is_final(record, results, rules):
            final = verdict(record, results, rules).verdict
            return "enough_evidence" if final in ("flake", "regression") else "answer_certain"
        if len(results) >= rules.rerun_budget:
            return "budget_used"
        return None

    remaining = list(order)
    while remaining:
        axis = remaining.pop(0)
        on_axis: list[RunResult] = []
        broken = 0
        for _ in range(rules.axis_runs[axis]):
            if reason := check_now():
                return stop(reason)
            if broken >= BROKEN_LIMIT:
                skipped.append(axis)
                break
            matching = {r.run_id for r in sort_runs(record, results).matching}
            setting = next_setting(axis, on_axis, matching)
            result = run(setting, len(on_axis) + 1, record.commit)
            results.append(result)
            on_axis.append(result)
            broken = broken + 1 if result.outcome in ("error", "timeout") else 0
            if proof := failing_commit_proof(sort_runs(record, results), rules):
                # More runs on the failing commit cannot make it a flake;
                # only the last good commit can (D47).
                note = _check_before_change(rules, run, record, results, proof)
                return stop(check_now() or "answer_certain")

        if axis == "repeat" and not checked_green:
            checked_green = True
            note, green_passed = _check_last_good_commit(
                rules, run, record, results, on_axis
            )
            if green_passed and "isolation" in remaining:  # rest of the regression proof
                remaining.remove("isolation")
                remaining.insert(0, "isolation")
    return stop(check_now() or "plan_finished")


def _check_before_change(
    rules: Rules, run: Runner, record: FailureRecord,
    results: list[RunResult], proof: list[RunResult],
) -> str | None:
    """Decision D48: run the setting that proved the flake on the last good
    commit until the same failure appears there.

    Returns why the check could not be done, or None.
    """
    if record.last_green_commit is None:
        return "no last good commit is known"
    if sort_runs(record, results).green_matching:
        return None  # already failed this way there (the order proof's path)
    setting = _setting_of([r for r in proof if r.outcome == "failed"][-1])
    for _ in range(rules.flake_control_runs):
        if len(results) >= rules.rerun_budget:
            return "the run budget ran out during the check"
        attempt = 1 + sum(1 for r in results if r.axis == setting.axis
                          and not r.commit.startswith(record.commit))
        try:
            result = run(setting, attempt, record.last_green_commit)
        except WorktreeError as error:  # decision D34
            return f"the last good commit could not be used: {error}"
        results.append(result)
        if result.outcome != "passed":
            return None  # the answer is now final: flake, or unknown
    return None


def _check_last_good_commit(
    rules: Rules, run: Runner, record: FailureRecord,
    results: list[RunResult], alone: list[RunResult],
) -> tuple[str | None, bool]:
    """Decision D31: only when every run alone failed the matching way.

    Returns (why the check could not be done, whether every run passed).
    """
    matching = {r.run_id for r in sort_runs(record, results).matching}
    if not alone or len(alone) < rules.axis_runs["repeat"]:
        return None, False
    if not all(r.run_id in matching for r in alone) or rules.control_runs == 0:
        return None, False
    if record.last_green_commit is None:
        return "no last good commit is known", False
    for attempt in range(1, rules.control_runs + 1):
        if len(results) >= rules.rerun_budget:
            return "the run budget ran out during the check", False
        try:
            result = run(repeat(), attempt, record.last_green_commit)
        except WorktreeError as error:  # decision D34
            return f"the last good commit could not be used: {error}", False
        results.append(result)
        if result.outcome != "passed":
            return None, False  # the answer is now final; the main loop stops
    return None, True
