"""Compare C001's same-process trigger with A's fresh-worktree repeat adapter.

This is a bounded integration probe, not full SIE triage or a benchmark. Raw
reruns remain private. Only a redacted Observation is handed to inference.
"""

import argparse
import json
import time
from pathlib import Path

from eval.contracts import Cost, Observation
from eval.io import write_jsonl
from eval.pilot import DETECTION_SHA, NODE
from eval.policies import witness_replay
from witness.harness.axes import repeat
from witness.harness.runner import run_single_test
from witness.rules import load_rules
from witness.schemas import FailureRecord


def run(repo: Path, python: Path, capture: Path, private: Path, output: Path, rules_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    if private.resolve().is_relative_to(root):
        raise ValueError("raw harness evidence must stay outside the shared checkout")
    source = json.loads(capture.read_text(encoding="utf-8"))
    if (source["commit"], source["test_id"]) != (DETECTION_SHA, NODE):
        raise ValueError("C001 capture identity differs")
    failures = [e for e in source["executions"] if any(
        t["outcome"] == "failed" and t["documented_assertion_seen"] for t in e["target_executions"])]
    if not failures:
        raise ValueError("capture contains no documented target failure")
    record = FailureRecord.model_validate_json(json.dumps(dict(
        failure_id="E001", repo="spulec/freezegun", commit=DETECTION_SHA,
        failed_at=failures[0]["started_at"], test_id=NODE, error_type="AssertionError",
        error_signature="AssertionError: assert 'tests.another_module' not in sys.modules.keys()",
        log_redacted="AssertionError at the documented sys.modules cleanup assertion; raw report withheld.",
        infra_signal=False)))
    private.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter()
    results = [run_single_test(repo_dir=repo.resolve(), python=python.absolute(),
               failure_id=record.failure_id, commit=DETECTION_SHA, test_id=NODE,
               attempt=i, setting=repeat()) for i in range(1, 4)]
    elapsed = time.perf_counter()-start
    write_jsonl(private / "run_results.jsonl", results)
    # Do not publish raw stdout/paths. The target passed/errored, so no failure
    # signature is needed in this shareable bounded probe.
    safe = [r.model_copy(update={"output_tail": "[withheld; private run evidence]",
                                 "failure_signature": None}) for r in results]
    observation = Observation(record=record, historically_flaky=True, results=safe)
    output.mkdir(parents=True, exist_ok=False)
    write_jsonl(output / "inputs.jsonl", [observation])
    prediction = witness_replay(observation, load_rules(rules_path), "C001-repeat-only-3-v1")
    prediction = prediction.model_copy(update={"method": "witness_repeat_probe", "cost": Cost(
        mode="fresh", reruns=3, worker_compute_s=sum(r.duration_s for r in results),
        wall_s=elapsed, model_calls=0, cache_hits=0, spend_inr=0.0)})
    write_jsonl(output / "predictions.jsonl", [prediction])
    print(json.dumps({"rerun_outcomes": [r.outcome for r in results],
                      "verdict": prediction.verdict, "action": prediction.action,
                      "reason": prediction.reason, "wall_s": elapsed}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rules", type=Path, default=Path("rules.yaml"))
    args = parser.parse_args()
    run(args.repo, args.python, args.capture, args.private, args.output, args.rules)
