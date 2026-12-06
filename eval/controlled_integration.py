"""Freeze causal labels, run B externally, then score the constructed pilot.

Answer generation reads only matched-control evidence. Neither the episode
adapter nor B's inference process receives this manifest/answer-key file.
"""

import argparse
import json
import subprocess
from pathlib import Path

from eval.collect import collect, load_run
from eval.contracts import Answer, Observation
from eval.controlled_cases import verify_manifest
from eval.io import digest, freeze, write_jsonl
from eval.policies import METHODS, baseline
from eval.reporting import write_report
from eval.scoring import score
from witness.schemas import FailureRecord, RunResult


def run(source: Path, source_python: Path, evidence: Path, private: Path, output: Path) -> None:
    source, source_python = source.resolve(), source_python.absolute()
    evidence, private, output = evidence.resolve(), private.resolve(), output.resolve()
    checkout = Path(__file__).resolve().parents[1]
    if private.is_relative_to(checkout) or private.is_relative_to(source):
        raise ValueError("private labels must stay outside both source checkouts")
    manifest = json.loads((evidence/"manifest.json").read_text(encoding="utf-8"))
    if not manifest or not all(c["causal_check_passed"] for c in manifest):
        raise ValueError("unresolved causal experiments cannot become verified labels")
    verify_manifest(evidence, manifest)
    private.mkdir(parents=True, exist_ok=False)
    output.mkdir(parents=True, exist_ok=False)
    source_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    answers = [Answer(
        failure_id=c["case_id"], repo=c["repo"], commit=c["commit"], test_id=c["test_id"],
        truth="regression", origin="constructed", prior_flake_verified=True,
        group_id=c["group_id"], split="development", review_status="verified",
        reviewer=c["reviewer"], evidence_ref=f"{c['case_id']}/causal-proof.json",
        source_urls=["https://github.com/spulec/freezegun/pull/407",
            f"https://github.com/spulec/freezegun/blob/{c['parent_commit']}/freezegun/api.py"],
        rationale="Unchanged real target passes before/after a product-only intervention; original and restored runs use the same interpreter/dependencies. Automated causal verification; not independent human adjudication.",
        cause_id=c["case_id"]+"-datetime-mapping",
    ) for c in manifest]
    answer_path = private/"answers.jsonl"
    write_jsonl(answer_path, answers)
    frozen_answers = digest(answer_path)  # BEFORE any Witness predictions
    (private/"answers-before-inference.sha256").write_text(frozen_answers+"\n")
    run_dirs, observations = [], []
    for case in manifest:
        case_id = case["case_id"]
        folder = evidence/case_id
        case_public = output/case_id
        case_public.mkdir()
        original = case["original_failure"]
        episode = private/f"{case_id}-episode.jsonl"
        subprocess.run([str(source_python), str(checkout/"eval/make_episode.py"),
            "--source", str(source), "--xml", str(folder/"evidence"/original["artifact"]),
            "--commit", case["commit"], "--parent", case["parent_commit"],
            "--observed-at", original["started_at"], "--case-id", case_id,
            "--repo-root", str(folder/"candidate"), "--output", str(episode)], cwd=source, check=True)
        runs_root = private/f"{case_id}-runs"
        command = [str(source_python), "-m", "witness", "triage", "--episode", str(episode),
            "--runs", str(runs_root), "--config-id", "no-model-v1-constructed", "--method", "no_model_triage",
            "--backend", "none",
            "--repo-dir", str(folder/"candidate"), "--python", str(evidence.parent.parent/"candidate-freezegun/.venv/Scripts/python.exe")]
        # Explicit target path is captured by the independent experiment, not
        # inferred from a truth label or model prediction.
        target_python = evidence.parent.parent/"candidate-freezegun/.venv/Scripts/python.exe"
        if not target_python.exists():
            raise ValueError("target interpreter absent; supply the pinned candidate layout")
        result = subprocess.run(command, cwd=source, capture_output=True, timeout=180)
        (private/f"{case_id}-triage.log").write_bytes(result.stdout+result.stderr)
        if result.returncode:
            raise ValueError(f"B's triage failed for {case_id}; inspect private log")
        (run_dir,) = list(runs_root.iterdir())
        prediction, _ = load_run(run_dir)
        run_dirs.append(run_dir)
        triage = json.loads((run_dir/"triage.json").read_text())
        record = FailureRecord.model_validate_json(json.dumps(triage["record"]))
        runs = [RunResult.model_validate_json(line) for line in
                (run_dir/"run_results.jsonl").read_text().splitlines() if line.strip()]
        record = record.model_copy(update={"log_redacted": "[withheld; private causal evidence]"})
        safe_runs = [r.model_copy(update={"output_tail": "[withheld; private execution output]"}) for r in runs]
        observations.append(Observation(record=record, historically_flaky=True, results=safe_runs))
        # Public fact sheet/patch, without outcome-derived answer rows.
        (case_public/"product.patch").write_bytes((folder/"product.patch").read_bytes())
        (case_public/"evidence-summary.json").write_text(json.dumps({
            k: case[k] for k in ("case_id", "origin", "commit", "parent_commit", "test_id",
                                 "test_unchanged", "parent", "changed", "restored",
                                 "causal_check_passed", "reviewer", "group_id", "limitations")}, indent=2)+"\n")
        print(f"{case_id}: actual pipeline {prediction.verdict}/{prediction.action}", flush=True)
    if digest(answer_path) != frozen_answers:
        raise ValueError("answer key changed after inference began")
    collection = output/"no-model"
    collect(run_dirs, collection, source_sha, {a.failure_id for a in answers})
    from eval.contracts import Prediction
    rows = [Prediction.model_validate_json(line) for line in (collection/"predictions.jsonl").read_text().splitlines()]
    write_jsonl(output/"inputs.jsonl", observations)
    configurations = [("no-model", rows)] + [(method, [baseline(o, method) for o in observations]) for method in METHODS]
    reports = []
    for name, predictions in configurations:
        prediction_file = collection/"predictions.jsonl" if name == "no-model" else output/f"{name}.jsonl"
        if name != "no-model":
            write_jsonl(prediction_file, predictions)
        result = score(answers, predictions)
        result.update(split="development", scope="constructed correlated development pilot; not held-out",
                      provenance={"answers_sha256": frozen_answers, "predictions_sha256": digest(prediction_file)})
        (output/f"{name}-score.json").write_text(json.dumps(result, indent=2)+"\n")
        freeze([answer_path, prediction_file], private/f"{name}-snapshot.json")
        reports.append(result)
    write_report(reports, output/"report")
    print("Constructed pilot complete; human review and natural regressions remain required.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--source-python", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    run(args.source, args.source_python, args.evidence, args.private, args.output)
