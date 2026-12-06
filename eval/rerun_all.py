"""Measured rerun-all reference: execute every configured attempt, no early stop.

Unlike replaying a cached policy, this baseline incurs real test executions.
No models are called and worker CPU time is left unmeasured. Raw logs remain
in an external private folder. Only the prediction is safe to publish by default.
"""

import argparse
import json
import time
from pathlib import Path

from eval.contracts import Cost, Prediction
from eval.io import digest, write_jsonl
from witness.harness.budget import fresh_setting
from witness.harness.runner import run_single_test
from witness.rules import load_rules
from witness.schemas import FailureRecord
from witness.verdict import verdict


def run(episode: Path, repo: Path, python: Path, private: Path, rules_path: Path) -> None:
    private = private.resolve()
    if private.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("raw baseline results must stay outside the shared checkout")
    private.mkdir(parents=True, exist_ok=False)
    record = FailureRecord.model_validate_json(json.dumps(json.loads(episode.read_text())["record"]))
    rules = load_rules(rules_path)
    results = []
    start = time.perf_counter()
    for axis in rules.axis_order:
        for attempt in range(1, rules.axis_runs[axis]+1):
            if len(results) >= rules.rerun_budget:
                break
            result = run_single_test(repo_dir=repo.resolve(), python=python.absolute(),
                failure_id=record.failure_id, commit=record.commit, test_id=record.test_id,
                attempt=attempt, setting=fresh_setting(axis, attempt))
            results.append(result)
            with (private/"run_results.jsonl").open("a", encoding="utf-8") as file:
                file.write(result.model_dump_json()+"\n")
    decision = verdict(record, results, rules)
    prediction = Prediction(failure_id=record.failure_id, method="rerun_all",
        config_id="rerun-all-v1-source-assertion", verdict=decision.verdict,
        action="quarantine" if decision.action == "quarantine_pr" else "escalate",
        evidence=decision.evidence, reason=decision.missing_evidence or decision.action,
        cost=Cost(mode="fresh", reruns=len(results), wall_s=time.perf_counter()-start,
                  worker_compute_s=None, model_calls=0, cache_hits=0, spend_inr=0.0))
    (private/"prediction.json").write_text(prediction.model_dump_json(indent=2)+"\n")
    metadata = {"rules_sha256": digest(rules_path), "episode_sha256": digest(episode),
                "implementation_sha256": digest(Path(__file__)),
                "process_elapsed_s": sum(r.duration_s for r in results),
                "worker_compute_s": None,
                "note": "All configured attempts run, including errors; no early-stop or broken-axis shortcut."}
    (private/"baseline.json").write_text(json.dumps(metadata, indent=2)+"\n")
    print(json.dumps({"method": prediction.method, "reruns": len(results),
                      "verdict": prediction.verdict, "action": prediction.action}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--rules", type=Path, default=Path("rules.yaml"))
    args = parser.parse_args()
    run(args.episode, args.repo, args.python, args.private, args.rules)
