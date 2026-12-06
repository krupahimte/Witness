"""Validate B's native prediction.json files from C's independent checkout.

No Witness runtime imports eval. Native outputs stay byte-for-byte intact;
JSONL is a transport wrapper for the scorer. Raw logs and answer keys are never
copied. Run fresh and replay collections separately to avoid double-counting.
"""

import argparse
import json
import re
from pathlib import Path

from eval.contracts import Observation, Prediction
from eval.io import digest, read_jsonl, unique, write_jsonl
from witness.schemas import FailureRecord, RunResult, Verdict

ACTION_ROUTES = {"quarantine_pr": "quarantine", "escalate": "escalate", "attribute": "escalate"}


def load_run(folder: Path) -> tuple[Prediction, dict]:
    if (folder/"agent_report.json").exists() and not (folder/"triage.json").exists():
        raise ValueError("Person A agent format: use eval.collect_person_a, not the Person B collector")
    prediction = Prediction.model_validate_json((folder/"prediction.json").read_text(encoding="utf-8"))
    triage = json.loads((folder/"triage.json").read_text(encoding="utf-8"))
    record = FailureRecord.model_validate_json(json.dumps(triage["record"]))
    verdict = Verdict.model_validate_json(json.dumps(triage["verdict"]))
    # A's act() integration intentionally writes an agent report in B's run
    # folder. Its presence is valid; both native verdicts must agree.
    if (folder/"agent_report.json").exists():
        agent = json.loads((folder/"agent_report.json").read_text(encoding="utf-8"))
        agent_verdict = Verdict.model_validate(agent["verdict"])
        if agent["failure_id"] != record.failure_id or agent_verdict != verdict:
            raise ValueError("combined A/B native reports disagree")
    if {prediction.failure_id, triage["failure_id"], record.failure_id, verdict.failure_id} != {record.failure_id}:
        raise ValueError("failure identity differs across native artifacts")
    if (prediction.method, prediction.config_id) != (triage["method"], triage["config_id"]):
        raise ValueError("method/config identity differs from triage provenance")
    if (prediction.verdict, prediction.action) != (verdict.verdict, ACTION_ROUTES[verdict.action]):
        raise ValueError("native prediction disagrees with the saved engine verdict/action")
    results_file = folder/"run_results.jsonl"
    results = read_jsonl(results_file, RunResult) if results_file.exists() else []
    run_ids = [r.run_id for r in results]
    if len(run_ids) != len(set(run_ids)) or run_ids != triage["run_ids"]:
        raise ValueError("duplicate, missing or reordered execution evidence")
    Observation(record=record, historically_flaky=False, results=results)
    if not set(prediction.evidence).issubset(run_ids):
        raise ValueError("verdict references absent execution evidence")
    if prediction.cost.reruns != len(results):
        raise ValueError("rerun count disagrees with saved target executions")
    if prediction.cost.mode == "replay" and prediction.cost.worker_compute_s is not None:
        raise ValueError("replay may not claim fresh worker compute")
    if prediction.cost.mode == "policy_only" and results:
        raise ValueError("policy_only cannot contain test executions")
    calls = triage["model_calls"]
    if prediction.cost.model_calls != len(calls):
        raise ValueError("model call count disagrees with triage provenance")
    if calls and prediction.cost.spend_inr == 0:
        raise ValueError("model spend cannot be called free without a pricing record")
    metadata = {"failure_id": prediction.failure_id, "mode": prediction.cost.mode,
                "method": prediction.method, "config_id": prediction.config_id,
                "prediction_sha256": digest(folder/"prediction.json"),
                "triage_sha256": digest(folder/"triage.json"),
                "run_results_sha256": digest(results_file) if results_file.exists() else None,
                "run_count": len(results),
                "outcomes": {name: sum(r.outcome == name for r in results)
                             for name in ("passed", "failed", "error", "skipped", "timeout")},
                "axis_order": triage["axis_order"], "stop_reason": triage["stop_reason"],
                "model_calls": calls, "versions": triage["versions"],
                "backend": triage.get("input", {}).get("backend", "not recorded"),
                "execution_id": triage.get("input", {}).get("execution_id"),
                "parallel_runs": any(r.workers > 1 for r in results),
                "model_errors": len(triage["errors"]),
                "cost_note": "B's worker_compute_s sums subprocess elapsed times; it is not measured aggregate parallel worker CPU time."}
    return prediction, metadata


def collect(folders: list[Path], output: Path, source_commit: str, expected_ids: set[str] | None = None,
            observations: Path | None = None) -> dict:
    if not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise ValueError("record the full Person B source commit")
    loaded = [load_run(folder) for folder in folders]
    predictions = [p for p, _ in loaded]
    ids = set(unique(predictions, "failure_id"))
    if expected_ids is not None and ids != expected_ids:
        raise ValueError("prediction cohort differs from expected input episode IDs")
    if len({(p.method, p.config_id, p.cost.mode) for p in predictions}) != 1:
        raise ValueError("collect one method, configuration and cost mode at a time")
    execution_ids = [m["execution_id"] for _, m in loaded if m["execution_id"]]
    if len(execution_ids) != len(set(execution_ids)):
        raise ValueError("the same original execution appears in multiple episodes")
    if observations is not None:
        from eval.junit_cohort import selected_provenance
        source_rows = [json.loads(line) for line in observations.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len(execution_ids) != len(loaded):
            raise ValueError("source-provenance validation requires execution_id for every selected episode")
        provenance = selected_provenance(source_rows, execution_ids)
        for _, metadata in loaded:
            metadata["original_observation_provenance"] = provenance[metadata["execution_id"]]
    output.mkdir(parents=True, exist_ok=False)
    # Preserve native JSON verbatim below. For scoring, do not call the sum of
    # parallel pytest-process wall times aggregate worker compute.
    scored = [p.model_copy(update={"cost": p.cost.model_copy(update={"worker_compute_s": None})})
              if m["parallel_runs"] else p for p, m in loaded]
    write_jsonl(output/"predictions.jsonl", scored)
    for i, folder in enumerate(folders, 1):
        target = output/f"run-{i:03d}"
        target.mkdir()
        (target/"prediction.json").write_bytes((folder/"prediction.json").read_bytes())
    manifest = {"source_commit": source_commit, "count": len(predictions),
                "runs": [m for _, m in loaded]}
    (output/"collection.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf-8")
    return manifest


def compare_replay(fresh: Prediction, replay: Prediction) -> dict:
    if fresh.cost.mode != "fresh" or replay.cost.mode != "replay":
        raise ValueError("provide a fresh output and its actual replay")
    fields = ("failure_id", "method", "config_id", "verdict", "action", "evidence", "reason", "ranked_commits")
    mismatches = [name for name in fields if getattr(fresh, name) != getattr(replay, name)]
    return {"identical_decision": not mismatches, "mismatched_fields": mismatches,
            "fresh_reruns": fresh.cost.reruns, "replayed_evidence": replay.cost.reruns,
            "fresh_wall_s": fresh.cost.wall_s, "replay_wall_s": replay.cost.wall_s,
            "note": "Replay wall time is not an inference speedup or new CI cost."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--observations", type=Path, help="original B observations; reject copied JUnit executions before scoring")
    args = parser.parse_args()
    result = collect(args.folders, args.output, args.source_commit, observations=args.observations)
    print(f"Validated and collected {result['count']} native prediction(s).")
