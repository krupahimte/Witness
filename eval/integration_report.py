"""Collect real B outputs, preserve native JSON, and build C001 comparisons.

The public natural case remains pending peer adjudication; no accuracy or FQR
is invented. Constructed cases live in a separate report and private answer key.
"""

import argparse
import json
from decimal import Decimal
from pathlib import Path

from eval.collect import collect, compare_replay, load_run
from eval.contracts import Answer, Observation, Prediction
from eval.io import digest, freeze, read_jsonl, write_jsonl
from eval.policies import METHODS, baseline
from eval.reporting import write_report
from eval.scoring import score
from witness.schemas import FailureRecord, RunResult


def one_run(root: Path) -> Path:
    folders = [p for p in root.iterdir() if p.is_dir() and (p/"prediction.json").exists()]
    if len(folders) != 1:
        raise ValueError(f"expected one run under {root.name}, found {len(folders)}")
    return folders[0]


def build(private: Path, source_commit: str, episode: Path, output: Path) -> None:
    private, output = private.resolve(), output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    collections = {}
    native = {}
    for name, folder in (("original-fresh", "fresh"), ("original-replay", "replay"),
                         ("no-model", "no-model-short"), ("sie-fresh", "sie-short"),
                         ("sie-replay", "sie-replay")):
        source = one_run(private/folder)
        collect([source], output/name, source_commit)
        native[name] = load_run(source)[0]
        collections[name] = read_jsonl(output/name/"predictions.jsonl", Prediction)
    checks = {"original_no_model": compare_replay(native["original-fresh"], native["original-replay"]),
              "live_sie_cache_only": compare_replay(native["sie-fresh"], native["sie-replay"])}
    if not all(check["identical_decision"] for check in checks.values()):
        raise ValueError("replay did not preserve the saved decision")
    (output/"replay-consistency.json").write_text(json.dumps(checks, indent=2)+"\n")
    record = FailureRecord.model_validate_json(json.dumps(json.loads(episode.read_text())["record"]))
    source_runs = one_run(private/"no-model-short")
    runs = read_jsonl(source_runs/"run_results.jsonl", RunResult)
    record = record.model_copy(update={"log_redacted": "[withheld; public source assertion retained]"})
    safe = [r.model_copy(update={"output_tail": "[withheld; private runtime evidence]"}) for r in runs]
    observation = Observation(record=record, historically_flaky=True, results=safe)
    write_jsonl(output/"inputs.jsonl", [observation])
    answer = Answer(failure_id=record.failure_id, repo=record.repo, commit=record.commit,
        test_id=record.test_id, truth="unresolved", origin="natural", prior_flake_verified=False,
        group_id="public-C001", split="development", review_status="pending",
        evidence_ref="C001-cleanup-verification-v2/proof.json",
        source_urls=["https://github.com/spulec/freezegun/pull/407"],
        rationale="Original repeat symptom reproduced. One-line upstream cleanup leaves a different failing assertion; natural cause adjudication remains pending.")
    answers_file = private/"C001-integration-answers.jsonl"
    write_jsonl(answers_file, [answer])
    rerun_all = Prediction.model_validate_json((private/"rerun-all/prediction.json").read_text())
    (output/"rerun-all").mkdir()
    (output/"rerun-all/prediction.json").write_bytes((private/"rerun-all/prediction.json").read_bytes())
    write_jsonl(output/"rerun-all/predictions.jsonl", [rerun_all])
    methods = [("no-model", collections["no-model"]), ("sie-fresh", collections["sie-fresh"]),
               ("rerun-all", [rerun_all])]
    methods += [(method, [baseline(observation, method)]) for method in METHODS]
    reports = []
    for name, predictions in methods:
        path = output/name/"predictions.jsonl"
        if not path.exists():
            path = output/f"{name}.jsonl"
            write_jsonl(path, predictions)
        result = score([answer], predictions)
        result.update(split="development", scope="public C001 integration only; pending natural cause",
                      provenance={"answers_sha256": digest(answers_file), "predictions_sha256": digest(path)})
        (output/f"{name}-score.json").write_text(json.dumps(result, indent=2)+"\n")
        freeze([answers_file, path], private/f"C001-{name}-snapshot.json")
        reports.append(result)
    write_report(reports, output/"report")
    ledger = json.loads((private/"sie-trial-ledger.json").read_text())
    settled = sum((Decimal(r["settled_credits"]) for r in ledger["reservations"]
                   if "settled_credits" in r), Decimal(0))
    usage = {"cap_credits": ledger["max_credits"], "request_cap": ledger["max_requests"],
             "inference_requests_dispatched": len(ledger["reservations"]),
             "settled_credits": str(settled),
             "unknown_charge_requests": sum("settled_credits" not in r for r in ledger["reservations"]),
             "rejected_quotes": ledger.get("rejected_quotes", []),
             "pii_cache_verified": json.loads((private/"sie-smoke-small.json").read_text())["status"] == "passed",
             "pipeline_cache_hits_on_replay": native["sie-replay"].cost.cache_hits,
             "scope": "PII smoke plus live Decide; classification/embedding/reranking blocked by quote limits. No INR conversion or frontier LLM benchmark."}
    (output/"credit-usage.json").write_text(json.dumps(usage, indent=2)+"\n")
    (output/"live-smoke.json").write_bytes((private/"sie-smoke-small.json").read_bytes())
    (output/"cleanup-counterfactual.json").write_bytes((private/"C001-cleanup-verification-v2/proof.json").read_bytes())
    summary = {"source_commit": source_commit, "native_outputs_validated": len(native),
               "replay_checks_passed": True, "natural_episodes": 1, "natural_verified_labels": 0,
               "natural_fqr": None, "credit_usage": usage,
               "fresh_reruns": {p.method: p.cost.reruns for p in (native["no-model"], native["sie-fresh"], rerun_all)},
               "limits": ["Public development case, not blind held-out evidence.",
                          "Same rerun count with and without live Decide; no demonstrated rerun saving.",
                          "The 20 vs 19 baseline difference is Windows broken-axis handling, not an AI benefit.",
                          "Natural cause labels and a representative held-out regression set remain pending."]}
    (output/"summary.json").write_text(json.dumps(summary, indent=2)+"\n")
    print(json.dumps({"native_outputs_validated": len(native), "natural_fqr": None,
                      "settled_sie_credits": str(settled), "replay_consistent": True}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--episode", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    build(args.private, args.source_commit, args.episode, args.output)
