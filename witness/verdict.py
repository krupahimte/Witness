"""The verdict engine: verdict(FailureRecord, [RunResult], Rules) -> Verdict.

A pure function: no I/O and no model calls, so the same inputs always give
the same answer. History is not an input. Rules are checked top to bottom:

  0. results that belong to another failure, test or commit -> ValueError
  1. infra_signal (Person B's deterministic rule)            -> infra
  2. any rerun on the failing commit failed differently       -> unknown
  3. 2+ matching failures, plus proof A, proof B or the order
     proof, and the same failure also seen on the last good
     commit (D47)                                              -> flake
  4. 6 alone + 2 whole-file matching failures, no passes,
     and every run on the last good commit passed             -> regression
  5. anything else                                            -> unknown

Passes and failures on the failing commit alone cannot tell "flaky all along"
from "a new bug that fails sometimes", so rule 3 needs the last good commit.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from witness.rules import Rules
from witness.schemas import FailureRecord, RunResult, Verdict
from witness.signature import Signature, compare, from_record, from_run

# Errors that missing files, packages, permissions or networks also cause.
# They can never prove a code regression.
SETUP_ERRORS = frozenset({
    "ImportError", "ModuleNotFoundError", "FileNotFoundError", "PermissionError",
    "ConnectionError", "ConnectionRefusedError", "ConnectionResetError",
    "TimeoutError", "OSError", "gaierror",
})

# Failures only under another time zone or locale may be a real bug.
NO_PROOF_B_AXES = frozenset({"repeat", "environment"})

# Axes that run other tests before the target, in a recorded order.
ORDER_AXES = frozenset({"isolation", "shuffled_order"})

Setting = tuple  # axis, seed, workers, env


def setting_key(result: RunResult) -> Setting:
    return (result.axis, result.seed, result.workers, tuple(sorted(result.env.items())))


@dataclass(frozen=True)
class Sorted:
    """The runs on each commit, with each failure compared to the original."""

    red: list[RunResult]        # failing commit
    green: list[RunResult]      # last good commit
    matching: list[RunResult]   # red failures that match the original
    different: list[RunResult]  # red failures that match something else
    green_matching: list[RunResult]  # green failures that match the original


def _check_inputs(record: FailureRecord, results: list[RunResult]) -> None:
    if len({r.run_id for r in results}) != len(results):
        raise ValueError("the same run appears twice")
    for r in results:
        if r.failure_id != record.failure_id or r.test_id != record.test_id:
            raise ValueError(f"run {r.run_id} belongs to another failure or test")
        on_red = r.commit.startswith(record.commit)
        on_green = bool(record.last_green_commit) and r.commit.startswith(
            record.last_green_commit
        )
        if not (on_red or on_green):
            raise ValueError(f"run {r.run_id} is on an unrelated commit {r.commit}")


def sort_runs(record: FailureRecord, results: list[RunResult]) -> Sorted:
    _check_inputs(record, results)
    original = from_record(record)
    red = [r for r in results if r.commit.startswith(record.commit)]
    green = [r for r in results if r not in red]

    def same_as_original(r: RunResult) -> str | None:
        if r.outcome != "failed":
            return None
        return compare(original, from_run(r) or Signature(None))

    # "cant_tell" counts for nothing
    matching = [r for r in red if same_as_original(r) in ("match", "message_match")]
    different = [r for r in red if same_as_original(r) == "different"]
    green_matching = [r for r in green
                      if same_as_original(r) in ("match", "message_match")]
    return Sorted(red, green, matching, different, green_matching)


def _ids(runs: Iterable[RunResult]) -> list[str]:
    return [r.run_id for r in runs]


def _describe(result: RunResult) -> str:
    found = result.failure_signature
    if found is None:
        return "no details"
    where = f" at {found.frames[-1].file}:{found.frames[-1].line}" if found.frames else ""
    return f"{found.error_type}{where}"


def flake_proof(runs: Sorted) -> list[RunResult] | None:
    """Return the runs that prove a flake, or None (decisions D23 and D24)."""
    passed = [r for r in runs.red if r.outcome == "passed"]
    matching_keys = {setting_key(r) for r in runs.matching}
    # Proof A: a pass and a matching failure under exactly the same setting.
    for key in matching_keys:
        same = [r for r in passed if setting_key(r) == key]
        if same:
            return same + [r for r in runs.matching if setting_key(r) == key]
    # Proof B: passes alone, never fails alone, and fails twice under one
    # exact order or parallel setting where it never passes.
    alone_passes = [r for r in passed if r.axis == "repeat"]
    fails_alone = any(r.axis == "repeat" and r.outcome == "failed" for r in runs.red)
    if not alone_passes or fails_alone:
        return None
    for key in matching_keys:
        if key[0] in NO_PROOF_B_AXES or any(setting_key(r) == key for r in passed):
            continue
        failures = [r for r in runs.matching if setting_key(r) == key]
        if len(failures) >= 2:
            return alone_passes + failures
    return None


def _alone_always_fails(runs: Sorted, rules: Rules) -> list[RunResult] | None:
    """Every run alone on the failing commit failed the matching way, and
    there were at least as many as rules.axis_runs["repeat"] (and 2+)."""
    alone = [r for r in runs.red if r.axis == "repeat"]
    needed = max(2, rules.axis_runs["repeat"])
    if len(alone) < needed or any(r not in runs.matching for r in alone):
        return None
    return alone


def order_dependence_proof(runs: Sorted, rules: Rules) -> list[RunResult] | None:
    """An order-dependent test (IDoFT "brittle"): it needs another test to run
    first. It fails alone every time, but passes when other tests run before
    it (with its whole file, or in a shuffled order).

    Returns the alone failures and the order passes, or None. Like proofs A
    and B, it is not enough for a flake on its own (rule 3, D47).
    """
    alone = _alone_always_fails(runs, rules)
    if alone is None:
        return None
    order_passes = [r for r in runs.red if r.outcome == "passed" and r.axis in ORDER_AXES]
    if not order_passes or any(r.outcome == "passed" for r in runs.red
                               if r.axis not in ORDER_AXES):
        return None
    return alone + order_passes


def failing_commit_proof(runs: Sorted, rules: Rules) -> list[RunResult] | None:
    """Proof A, B or the order proof on the failing commit, with enough
    matching failures.

    Not enough for a flake on its own: see rule 3 and before_change_proof.
    """
    proof = flake_proof(runs) or order_dependence_proof(runs, rules)
    return proof if proof and len(runs.matching) >= rules.stop_after_failures else None


def order_reason(record: FailureRecord, results: list[RunResult], rules: Rules) -> str | None:
    """For a flake proven by the order proof: the order evidence, in words."""
    runs = sort_runs(record, results)
    if flake_proof(runs) or not order_dependence_proof(runs, rules):
        return None
    alone = [r for r in runs.red if r.axis == "repeat"]
    parts = [f"fails alone every time (0/{len(alone)} passed)"]
    for axis, label in (("isolation", "with its file"), ("shuffled_order", "shuffled")):
        on_axis = [r for r in runs.red if r.axis == axis]
        if on_axis:
            passed = sum(1 for r in on_axis if r.outcome == "passed")
            parts.append(f"{label} {passed}/{len(on_axis)} passed")
    return ("order-dependent flake: " + "; ".join(parts)
            + f"; the same failure on the last good commit "
              f"({len(runs.green_matching)} run(s))")


def before_change_proof(runs: Sorted) -> list[RunResult]:
    """Decision D47: the same failure on the last good commit, so the test was
    already flaky before this change."""
    return runs.green_matching


def regression_proof(record: FailureRecord, runs: Sorted, rules: Rules) -> bool:
    """Decision D25: fails alone and with its file, passes on the last good commit."""
    original_type = from_record(record).error_type or ""
    if original_type.rsplit(".", 1)[-1] in SETUP_ERRORS:
        return False
    alone = sum(1 for r in runs.matching if r.axis == "repeat")
    whole_file = sum(1 for r in runs.matching if r.axis == "isolation")
    green_passes = [r for r in runs.green if r.outcome == "passed"]
    return (
        rules.axis_runs["repeat"] >= 2
        and alone >= rules.axis_runs["repeat"]
        and whole_file >= rules.axis_runs["isolation"]
        and not any(r.outcome == "passed" for r in runs.red)
        and rules.control_runs >= 1
        and len(green_passes) >= rules.control_runs
        and len(green_passes) == len(runs.green)
    )


def missing_evidence(record: FailureRecord, runs: Sorted, rules: Rules) -> str:
    """Say what is missing, most important first."""
    green_bad = [r for r in runs.green if r.outcome != "passed"]
    if green_bad:
        return (f"the test also does not pass on the last good commit "
                f"({green_bad[0].outcome} on {green_bad[0].commit[:10]})")
    count = len(runs.matching)
    if count == 0:
        return "the original failure was not reproduced"
    if count < rules.stop_after_failures:
        return f"only {count} matching failure(s); {rules.stop_after_failures} needed"
    if failing_commit_proof(runs, rules):
        if record.last_green_commit is None:
            return ("fails intermittently, but there is no last good commit to show "
                    "it failed before this change")
        if not runs.green:
            return ("fails intermittently, but it was not run on the last good "
                    "commit to show it failed before this change")
        return (f"fails intermittently, but never failed this way in "
                f"{len(runs.green)} run(s) on the last good commit; "
                f"it may be a new intermittent bug")
    if not any(r.outcome == "passed" for r in runs.red):
        if record.last_green_commit is None:
            return "fails every time, but there is no last good commit to compare"
        if not runs.green:
            return "fails every time, but it was not run on the last good commit"
        return "fails every time, but not yet on every required kind of run"
    if all(r.axis == "environment" for r in runs.matching):
        return "fails only under another time zone or locale, which may be a real bug"
    return "the matching failures never repeated under one exact setting"


def verdict(record: FailureRecord, results: list[RunResult], rules: Rules) -> Verdict:
    runs = sort_runs(record, results)
    counts = dict(
        failure_id=record.failure_id,
        pass_count=sum(1 for r in runs.red if r.outcome == "passed"),
        fail_count=len(runs.matching),
    )
    if record.infra_signal:
        return Verdict(verdict="infra", action="escalate", evidence=[], **counts)
    if runs.different:
        seen = sorted({_describe(r) for r in runs.different})
        return Verdict(
            verdict="unknown", action="escalate", evidence=_ids(runs.different),
            missing_evidence=(
                f"the original failure was not reproduced; {len(runs.different)} "
                f"rerun(s) failed differently: {'; '.join(seen)}"
            ),
            **counts,
        )
    if (proof := failing_commit_proof(runs, rules)) and (before := before_change_proof(runs)):
        return Verdict(verdict="flake", action="quarantine_pr",
                       evidence=_ids(proof + before), **counts)
    if regression_proof(record, runs, rules):
        return Verdict(verdict="regression", action="attribute",
                       evidence=_ids(runs.matching + runs.green), **counts)
    return Verdict(
        verdict="unknown", action="escalate", evidence=_ids(runs.matching),
        missing_evidence=missing_evidence(record, runs, rules), **counts,
    )


def answer_is_final(record: FailureRecord, results: list[RunResult], rules: Rules) -> bool:
    """True when more runs cannot change the answer (decisions D30-D32)."""
    if record.infra_signal:
        return True
    runs = sort_runs(record, results)
    if runs.different:
        return True
    if verdict(record, results, rules).verdict in ("flake", "regression"):
        return True
    if any(r.outcome != "passed" for r in runs.green):
        # A test that fails alone every time and also failed this way on the
        # last good commit may still pass with other tests run first (the
        # order proof), so the order axes are still worth running.
        return not _order_proof_possible(runs, rules)
    return False


def _order_proof_possible(runs: Sorted, rules: Rules) -> bool:
    """True while the order axes still have runs left that could pass."""
    order_runs = sum(1 for r in runs.red if r.axis in ORDER_AXES)
    return (
        bool(runs.green_matching)
        and _alone_always_fails(runs, rules) is not None
        and not any(r.outcome == "passed" for r in runs.red)
        and order_runs < sum(rules.axis_runs[axis] for axis in ORDER_AXES)
    )
