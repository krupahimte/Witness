"""Person B: the triage workflow for one failure (the plan's "recipe.py").

Not A's witness/repro.py, which builds reproduction recipes. This module
decides whether a failure is investigated and then hands over to A's code:

1. witness.infra decides `infra_signal`. If it is set, A's verdict engine
   answers with zero reruns. A model suggestion can never set it.
2. Otherwise the models may guess a category (axis order only), a route and
   similar past failures. Any model problem leaves the fields empty.
3. Every route ends in an investigation unless a team-approved policy says
   otherwise; reputation alone never suppresses a failure.
4. A's record_investigation, verdict and build_recipe do the rest.

Only A's verdict engine issues a verdict. Files written here are new files in
the run folder and are never replaced.
"""

import dataclasses
import json
import os
import platform
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import Field

from witness import infra, retrieval, triage_models
from witness.harness.axes import AxisRun
from witness.harness.budget import Runner
from witness.harness.runner import run_single_test
from witness.harness.store import (
    StoreError,
    create_run_dir,
    load_investigation,
    load_results,
    record_investigation,
    replay_runner,
    write_recipe,
)
from witness.repro import build_recipe
from witness.rules import Rules
from witness.schemas import Axis, Contract, FailureRecord, NonEmpty, Verdict
from witness.sie.backend import Backend, ModelCall
from witness.sie.factory import complete_provenance
from witness.verdict import order_reason
from witness.verdict import verdict as run_verdict

VERSION = "witness-triage-v1"
TRIAGE_FILE = "triage.json"
PREDICTION_FILE = "prediction.json"

# PENDING TEAM AGREEMENT: the one table from A's actions to route names.
# Nothing maps to "release": no verdict today allows releasing a failure.
ACTION_ROUTES: dict[str, str] = {
    "quarantine_pr": "quarantine",
    "escalate": "escalate",
    "attribute": "escalate",
}

# PENDING TEAM DECISION: what a model "existing_quarantine" route does.
#   investigate - rerun as usual (default; reputation never suppresses)
#   no_reruns   - skip reruns; the engine then answers unknown / escalate
QuarantinePolicy = Literal["investigate", "no_reruns"]
DEFAULT_QUARANTINE_POLICY: QuarantinePolicy = "investigate"

# The methods the CLI accepts, and what each one does. Recorded in triage.json.
METHOD_SEMANTICS: dict[str, str] = {
    "no_model_triage": "infra rule shortcut; the triage models are skipped; "
                       "retrieval uses simple matching only (stage match, no "
                       "model); then reruns in rules.axis_order (backend none)",
    "sie_assisted": "infra rule shortcut, then SIE models may fill triage fields "
                    "(category, axis order, route, similar past); any model "
                    "problem leaves them empty",
    "rerun_all": "baseline: no infra shortcut and no models; every failure is "
                 "investigated with rules.axis_order and the unchanged budget",
}

Route = Literal["quarantine", "escalate", "release"]
CostMode = Literal["fresh", "replay", "policy_only"]


class Cost(Contract):
    """None means not measured, never zero."""

    mode: CostMode
    reruns: int | None = Field(default=None, ge=0)
    worker_compute_s: float | None = Field(default=None, ge=0)
    wall_s: float | None = Field(default=None, ge=0)
    model_calls: int | None = Field(default=None, ge=0)
    cache_hits: int | None = Field(default=None, ge=0)
    spend_inr: float | None = Field(default=None, ge=0)


class Prediction(Contract):
    """Witness-only output file, shaped for Person C's scorer."""

    failure_id: NonEmpty
    method: NonEmpty
    config_id: NonEmpty
    verdict: Literal["flake", "regression", "infra", "unknown"]
    action: Route
    evidence: list[NonEmpty] = Field(default_factory=list)
    reason: NonEmpty
    cost: Cost
    ranked_commits: list[NonEmpty] = Field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class TriageResult:
    run_dir: Path
    record: FailureRecord
    verdict: Verdict
    prediction: Prediction
    triage: dict[str, Any]


def check_order(order: Sequence[str]) -> list[Axis]:
    """The axis order must list each of the five axes exactly once."""
    if sorted(order) != sorted(get_args(Axis)):
        raise ValueError(f"axis order must list each axis exactly once: {list(order)}")
    return list(order)  # type: ignore[arg-type]


def _write_new(path: Path, text: str) -> None:
    """Write a file that must not exist yet, and reach the disk."""
    with path.open("x", encoding="utf-8", newline="\n") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())


def _error(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def _calls(calls: Sequence[ModelCall]) -> list[dict[str, Any]]:
    return [dataclasses.asdict(call) for call in calls]


def _with_model_fields(
    record: FailureRecord,
    guess: triage_models.TriageGuess | None,
    found: retrieval.RetrievalResult | None,
    errors: list[str],
) -> FailureRecord:
    """Copy the model fields that are present onto a validated record.

    infra_signal is never touched. An invalid model field is dropped with its
    error; the rest of the record stays as it was.
    """
    updates: dict[str, Any] = {}
    if guess is not None:
        if guess.category_guess is not None:
            updates["category_guess"] = guess.category_guess
            updates["category_conf"] = guess.category_conf
        if guess.decide is not None:
            updates["decide"] = guess.decide
            updates["decide_conf"] = guess.decide_conf
    if found is not None:
        similar = list(dict.fromkeys(
            item for item in found.similar_past if item != record.failure_id
        ))
        if similar:
            updates["similar_past"] = similar
        if found.cluster_id is not None:
            updates["cluster_id"] = found.cluster_id
    base = record.model_dump()
    kept: dict[str, Any] = {}
    for name, value in updates.items():
        try:
            FailureRecord.model_validate(base | kept | {name: value})
        except ValueError as error:
            errors.append(f"model field {name} rejected: {_error(error)}")
            continue
        kept[name] = value
    for pair in (("category_guess", "category_conf"), ("decide", "decide_conf")):
        if (pair[0] in kept) != (pair[1] in kept):  # never keep half a guess
            kept.pop(pair[0], None)
            kept.pop(pair[1], None)
    return FailureRecord.model_validate(base | kept)


def _route(
    record: FailureRecord, rules: Rules, policy: QuarantinePolicy, notes: list[str]
) -> Literal["investigate", "no_reruns"]:
    if record.decide == "infra":
        notes.append("model suggested infra; the infra rule did not fire, so it "
                     "is investigated (a model never sets infra_signal)")
    if record.decide != "existing_quarantine":
        return "investigate"
    notes.append(f"model suggested existing_quarantine; policy {policy!r} "
                 "(pending team decision)")
    if policy == "investigate":
        return "investigate"
    threshold = rules.decide_threshold
    if threshold is None or record.decide_conf is None or record.decide_conf < threshold:
        notes.append("decide_threshold unset or not met; investigated instead")
        return "investigate"
    return "no_reruns"


def _reason(result: Verdict, evidence: infra.InfraEvidence,
            order_note: str | None = None) -> str:
    if result.missing_evidence:
        return result.missing_evidence
    if result.verdict == "infra":
        detail = "; ".join(evidence.reasons) or "no reason given"
        return f"infra rule {evidence.rule_version} fired: {detail}"
    if result.verdict == "flake" and order_note:
        return order_note
    return (f"{result.verdict}: {result.fail_count} matching failure(s), "
            f"{result.pass_count} pass(es) on the failing commit")


def triage(
    record: FailureRecord,
    *,
    rules: Rules,
    runs_root: Path,
    runner: Runner,
    config_id: str,
    mode: Literal["fresh", "replay"],
    backend: Backend,
    history: Sequence[retrieval.HistoryItem] = (),
    concurrent: Sequence[infra.Concurrent] = (),
    method: str = "witness_triage",
    rerun_all: bool = False,
    skip_models: bool = False,
    existing_quarantine: bool = False,
    quarantine_policy: QuarantinePolicy = DEFAULT_QUARANTINE_POLICY,
    order_override: Sequence[Axis] | None = None,
    provenance: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> TriageResult:
    """Triage one failure end to end and write triage.json and prediction.json.

    order_override fixes the axis order (used to replay a saved investigation
    exactly); otherwise the model's order or rules.axis_order is used.

    rerun_all: skip the infra shortcut, the models and retrieval, and always
    investigate with rules.axis_order (the baseline method). The infra
    evidence is still computed and recorded, but not acted on.
    skip_models: do not call the triage models at all (a note says so), and
    run retrieval at stage "match" only (simple matching, no model).
    existing_quarantine: evidence that the test is already quarantined, passed
    to the triage models; without it they never route existing_quarantine.
    provenance: the backend's record from witness.sie.factory.make_backend;
    model ids, revisions seen and credits used are added before it is saved.
    triage.json `sie_ledger` is the backend's attempt ledger (BudgetedBackend),
    or null when the backend keeps none.
    """
    started = time.perf_counter()
    errors: list[str] = []
    notes: list[str] = []
    if record.infra_signal:
        raise ValueError("the input record already has infra_signal; only "
                         "witness.infra may set it")

    evidence = infra.infra_evidence(record, concurrent)
    guess: triage_models.TriageGuess | None = None
    found: retrieval.RetrievalResult | None = None
    results = []
    stop_reason = control_note = None
    order: list[Axis] | None = None
    order_source = None

    if rerun_all:
        route = "investigate"
        order, order_source = check_order(rules.axis_order), "rules"
        if order_override is not None and list(order_override) != order:
            notes.append("rerun_all uses rules.axis_order; the given axis order "
                         f"{list(order_override)} was not used")
        if evidence.signal:
            notes.append("rerun_all: the infra rule fired but was not acted on")
        run_dir, done = record_investigation(runs_root, record, rules, runner, order)
        results, stop_reason, control_note = (
            done.results, done.stop_reason, done.control_note)
        result = run_verdict(record, results, rules)
    elif evidence.signal:
        route = "infra_rule"
        record = FailureRecord.model_validate(record.model_dump() | {"infra_signal": True})
        result = run_verdict(record, [], rules)
        run_dir = create_run_dir(runs_root)
    else:
        if skip_models:
            notes.append(f"models skipped: {method}")
        else:
            try:
                guess = triage_models.guess(record, backend, rules.models,
                                            existing_quarantine=existing_quarantine)
                if guess.error:
                    errors.append(f"triage models: {guess.error}")
            except Exception as error:  # noqa: BLE001 - conservative route
                errors.append(f"triage models: {_error(error)}")
        try:
            found = retrieval.find_similar(record, history, backend, rules.models,
                                           stage="match" if skip_models else "auto")
            if found.error:
                errors.append(f"retrieval: {found.error}")
        except Exception as error:  # noqa: BLE001 - conservative route
            errors.append(f"retrieval: {_error(error)}")
        record = _with_model_fields(record, guess, found, errors)
        route = _route(record, rules, quarantine_policy, notes)

        if order_override is not None:
            order, order_source = check_order(order_override), "override"
        elif guess is not None and guess.axis_order is not None:
            try:
                order, order_source = check_order(guess.axis_order), "model"
            except ValueError as error:
                errors.append(f"model axis order rejected: {error}")
        if order is None:
            order, order_source = check_order(rules.axis_order), "rules"

        if route == "investigate":
            run_dir, done = record_investigation(runs_root, record, rules, runner, order)
            results, stop_reason, control_note = (
                done.results, done.stop_reason, done.control_note)
        else:
            run_dir = create_run_dir(runs_root)
        result = run_verdict(record, results, rules)

    write_recipe(run_dir, build_recipe(record, results, result, control_note))

    calls = [*(guess.calls if guess else []), *(found.calls if found else [])]
    wall = time.perf_counter() - started
    cost_mode: CostMode = "policy_only" if not results else mode
    if mode == "replay" and results:
        compute = None  # no test ran now; saved durations are not fresh cost
    elif any(r.axis == "xdist" or r.workers > 1 for r in results):
        compute = None  # one elapsed time covers several workers: compute unknown
    else:
        compute = sum(r.duration_s for r in results)
    elapsed = sum(r.duration_s for r in results)
    credits_known = all(call.credits is not None for call in calls)
    cost = Cost(
        mode=cost_mode, reruns=len(results), worker_compute_s=compute, wall_s=wall,
        model_calls=len(calls), cache_hits=sum(1 for c in calls if c.cached),
        spend_inr=0.0 if not calls else None,  # credits have no agreed INR rate
    )
    prediction = Prediction(
        failure_id=record.failure_id, method=method, config_id=config_id,
        verdict=result.verdict, action=ACTION_ROUTES[result.action],
        evidence=list(dict.fromkeys(result.evidence)), reason=_reason(result, evidence, order_reason(record, results, rules)
                                      if result.verdict == "flake" else None),
        cost=cost,
        ranked_commits=list(dict.fromkeys(s.commit for s in result.suspects or [])),
    )
    details: dict[str, Any] = {
        "version": VERSION,
        "failure_id": record.failure_id,
        "config_id": config_id,
        "method": method,
        "method_semantics": METHOD_SEMANTICS.get(method),
        "rerun_all": rerun_all,
        "models_skipped": skip_models or rerun_all,
        "existing_quarantine_evidence": existing_quarantine,
        "route": route,
        "notes": notes,
        "errors": errors,
        "infra": dataclasses.asdict(evidence),
        "guess": None if guess is None else {
            k: v for k, v in dataclasses.asdict(guess).items() if k != "calls"},
        "retrieval": None if found is None else {
            "similar_past": found.similar_past, "cluster_id": found.cluster_id,
            "candidates": [dataclasses.asdict(c) for c in found.candidates],
            "excluded": found.excluded, "method": found.method, "error": found.error},
        "model_calls": _calls(calls),
        "sie_ledger": (list(backend.ledger) if isinstance(
            getattr(backend, "ledger", None), list) else None),
        "provenance": (None if provenance is None else
                       complete_provenance(provenance, backend, calls, rules.models)),
        "model_credits_known": credits_known,
        "axis_order": order, "axis_order_source": order_source,
        "stop_reason": stop_reason, "control_note": control_note,
        "run_ids": [r.run_id for r in results],
        "verdict": result.model_dump(mode="json"),
        "policy": {
            "existing_quarantine": quarantine_policy,
            "existing_quarantine_status": "pending team decision",
            "decide_threshold": rules.decide_threshold,
            "action_routes": ACTION_ROUTES,
            "action_routes_status": "pending team agreement",
        },
        "cost_notes": {
            "spend_inr": "0.0 only when no model call was made; otherwise null "
                         "because model credits have no agreed INR rate",
            "worker_compute_s": "null in replay mode (saved runs are not fresh "
                                "cost) and whenever an xdist run is included (one "
                                "elapsed time covers several workers)",
            "subprocess_elapsed_s": "sum of each rerun's pytest subprocess elapsed "
                                    "seconds, xdist included; in replay mode these "
                                    "are the saved runs' times",
        },
        "subprocess_elapsed_s": elapsed,
        "subprocess_elapsed_from": "saved runs" if mode == "replay" else "this run",
        "versions": {
            "triage": VERSION, "infra_rule": evidence.rule_version,
            "triage_models": triage_models.METHOD_VERSION,
            "retrieval": retrieval.METHOD_VERSION,
            "python": platform.python_version(),
        },
        "record": record.model_dump(mode="json"),
    } | (extra or {})
    _write_new(run_dir / TRIAGE_FILE, json.dumps(details, indent=2) + "\n")
    _write_new(run_dir / PREDICTION_FILE, prediction.model_dump_json(indent=2) + "\n")
    return TriageResult(run_dir, record, result, prediction, details)


def real_runner(
    *, repo_dir: Path, python: Path, failure_id: str, test_id: str,
    timeout_s: float = 60.0,
) -> Runner:
    """A Runner that really runs the test with A's harness."""

    def run(setting: AxisRun, attempt: int, commit: str):
        return run_single_test(
            repo_dir=repo_dir, python=python, failure_id=failure_id, commit=commit,
            test_id=test_id, attempt=attempt, setting=setting, timeout_s=timeout_s,
        )

    return run


def saved_runner(run_dir: Path, failure_id: str) -> tuple[Runner, list[Axis] | None]:
    """Replay a saved investigation: its runner, and its axis order if saved."""
    runner = replay_runner(load_results(run_dir), failure_id)
    try:
        order: list[Axis] | None = list(load_investigation(run_dir).order)
    except StoreError:  # a folder without a summary still replays
        order = None
    return runner, order
