"""Exercise the full workflow with obvious TOY data, not published benchmark scores.

This developer demonstration writes its answer key under a separate private root.
Do not run this file inside the blind inference environment for a real benchmark.
"""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

from eval.contracts import Answer, Observation
from eval.io import digest, freeze, write_jsonl
from eval.policies import METHODS, baseline, witness_replay
from eval.reporting import write_report
from eval.scoring import score
from witness.rules import load_rules
from witness.schemas import FailureRecord, FailureSignature, RunResult, StackFrame


def run(output: Path, private: Path, rules_path: Path) -> None:
    if private.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("toy answer key must also stay outside the shared checkout")
    output.mkdir(parents=True, exist_ok=False)
    private.mkdir(parents=True, exist_ok=False)
    observations, answers = [], []
    truths = ["regression"]*10 + ["flake", "infra", "unresolved"]
    rules = load_rules(rules_path)
    for i, truth in enumerate(truths):
        case = f"TOY-{i:02d}"
        red, green = f"{i+1:040x}", f"{i+100:040x}"
        frame = StackFrame(file="toy.py", symbol="test_x", line=10)
        record = FailureRecord(
            failure_id=case, repo="toy/arithmetic", commit=red, last_green_commit=green,
            failed_at=datetime(2026, 12, 1, tzinfo=UTC), test_id="toy.py::test_x",
            error_signature="AssertionError: expected 1 got 2", error_type="AssertionError",
            stack_frames=[frame], log_redacted="[TOY] arithmetic only", infra_signal=truth == "infra")
        signatures = FailureSignature(error_type="AssertionError", message="expected 1 got 2",
                                      frames=[frame])
        # One unsafe quarantine, six demonstrated regressions, three abstentions.
        # The remaining examples exercise the other confusion-matrix rows.
        plan = []
        if i == 0 or truth == "flake":
            plan = [(red, "repeat", "passed"), (red, "repeat", "failed"),
                    (red, "repeat", "failed")]
        elif 1 <= i <= 6:
            plan = [(red, "repeat", "failed")]*rules.axis_runs["repeat"]
            plan += [(green, "repeat", "passed")]*rules.control_runs
            plan += [(red, "isolation", "failed")]*rules.axis_runs["isolation"]
        results = []
        for n, (commit, axis, outcome) in enumerate(plan, 1):
            results.append(RunResult(
                run_id=f"{case}-r{n}", failure_id=case, commit=commit,
                test_id=record.test_id, axis=axis, attempt=n, outcome=outcome,
                exit_status=1 if outcome == "failed" else 0, duration_s=0.0,
                output_tail="[TOY] invented execution for arithmetic testing",
                failure_signature=signatures if outcome == "failed" else None))
        observations.append(Observation(record=record, historically_flaky=True, results=results))
        answers.append(Answer(
            failure_id=case, repo=record.repo, commit=red, test_id=record.test_id, truth=truth,
            origin="constructed", prior_flake_verified=True, group_id=f"TOY-G{i}", split="test",
            review_status="pending" if truth == "unresolved" else "verified",
            reviewer="TOY arithmetic oracle", evidence_ref=f"TOY/{case}",
            source_urls=["https://example.invalid/TOY"], rationale="Invented arithmetic check only"))
    answer_path, input_path = private / "toy-answers.jsonl", output / "toy-inputs.jsonl"
    write_jsonl(answer_path, answers)
    write_jsonl(input_path, observations)
    reports = []
    for method in (*METHODS, "witness_replay"):
        rows = [witness_replay(o, rules, digest(rules_path)) if method == "witness_replay"
                else baseline(o, method) for o in observations]
        path = output / f"{method}.jsonl"
        write_jsonl(path, rows)
        freeze([answer_path, path], output / f"{method}-snapshot.json")
        result = score(answers, rows)
        result.update(split="test", toy=True, provenance={"answers_sha256": digest(answer_path),
                                                        "predictions_sha256": digest(path)})
        (output / f"{method}-score.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
        reports.append(result)
    write_report(reports, output / "report", toy=True)
    print("TOY ONLY: 13 invented episodes; charts and comparison written. No benchmark claim.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--rules", type=Path, default=Path("rules.yaml"))
    args = parser.parse_args()
    run(args.output, args.private, args.rules)
