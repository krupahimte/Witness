"""Choose which runs to do, and when to stop. This does not issue verdicts."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from witness.harness.axes import (
    TIMEZONES, AxisRun, environment, isolation, parallel, repeat, shuffled,
)
from witness.rules import Rules
from witness.schemas import Axis, RunResult

BROKEN_LIMIT = 2  # errors or timeouts in a row before an axis is skipped

# Runs one setting; the number is the attempt within that axis, from 1.
Runner = Callable[[AxisRun, int], RunResult]
StopReason = Literal["enough_evidence", "budget_used", "plan_finished"]


@dataclass(frozen=True)
class Investigation:
    results: list[RunResult]
    stop_reason: StopReason
    skipped_axes: list[Axis]


def setting_for(axis: Axis, attempt: int) -> AxisRun:
    """Fixed choices, so the same plan can be repeated later."""
    match axis:
        case "repeat":
            return repeat()
        case "environment":
            return environment(TIMEZONES[(attempt - 1) % len(TIMEZONES)])
        case "isolation":
            return isolation()
        case "shuffled_order":
            return shuffled(seed=attempt)
        case "xdist":
            return parallel(2 if attempt % 2 else 4)


def enough_evidence(results: list[RunResult], stop_after_failures: int) -> bool:
    """Failures alone could be a real bug, so a pass is needed too."""
    outcomes = [result.outcome for result in results]
    return outcomes.count("failed") >= stop_after_failures and "passed" in outcomes


def investigate(
    rules: Rules, run: Runner, order: Sequence[Axis] | None = None
) -> Investigation:
    """Run until there is enough evidence or nothing left to try.

    order may come from the LLM. It can only rearrange the axes: the number of
    runs always comes from rules.
    """
    order = rules.axis_order if order is None else order
    if sorted(order) != sorted(rules.axis_order):
        raise ValueError("order must list each axis exactly once")

    results: list[RunResult] = []
    skipped: list[Axis] = []

    def finish(reason: StopReason) -> Investigation:
        return Investigation(results, reason, skipped)

    for axis in order:
        broken = 0
        for attempt in range(1, rules.axis_runs[axis] + 1):
            if len(results) >= rules.rerun_budget:
                return finish("budget_used")
            if broken >= BROKEN_LIMIT:
                skipped.append(axis)
                break
            result = run(setting_for(axis, attempt), attempt)
            results.append(result)
            if enough_evidence(results, rules.stop_after_failures):
                return finish("enough_evidence")
            broken = broken + 1 if result.outcome in ("error", "timeout") else 0
    if len(results) >= rules.rerun_budget:
        return finish("budget_used")
    return finish("plan_finished")
