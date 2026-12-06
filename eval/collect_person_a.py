"""Collect A's model-free agent_report.json without using B's triage format."""

import argparse
import json
import re
from pathlib import Path

from eval.contracts import Cost, Prediction
from eval.io import digest, read_jsonl, unique, write_jsonl
from witness.schemas import FailureRecord, RunResult, Verdict


def load_agent(folder: Path, record_file: Path, config_id: str) -> tuple[Prediction, dict]:
    if (folder/"triage.json").exists() and not (folder/"agent_report.json").exists():
        raise ValueError("not A's renamed agent format; do not mix A and B collectors")
    report = json.loads((folder/"agent_report.json").read_text(encoding="utf-8"))
    record = FailureRecord.model_validate_json(record_file.read_text(encoding="utf-8"))
    if report["route"] != "investigated" or report["verdict"] is None:
        raise ValueError("this adapter requires an investigated, model-free agent run")
    if report["order_source"] != "rules" or report["explanation_source"] != "code":
        raise ValueError("live/cached model accounting is not measured by this model-free adapter")
    verdict = Verdict.model_validate(report["verdict"])
    recipe = json.loads((folder/"recipe.json").read_text(encoding="utf-8"))
    original = Verdict.model_validate(recipe["verdict"])
    if verdict.model_dump(exclude={"suspects"}) != original.model_dump(exclude={"suspects"}):
        raise ValueError("agent and investigation verdict disagree")
    if not (report["failure_id"] == verdict.failure_id == record.failure_id == recipe["failure_id"]
            and report["test_id"] == record.test_id == recipe["test_id"]
            and recipe["commit"] == record.commit and recipe["last_green_commit"] == record.last_green_commit):
        raise ValueError("agent execution identity/control commit mismatch")
    runs = read_jsonl(folder/"run_results.jsonl", RunResult)
    summary = json.loads((folder/"investigation.json").read_text(encoding="utf-8"))
    ids = [r.run_id for r in runs]
    if len(ids) != len(set(ids)) or ids != summary["run_ids"] or not set(verdict.evidence).issubset(ids):
        raise ValueError("agent run/evidence IDs do not reconcile")
    if any((r.failure_id, r.test_id) != (record.failure_id, record.test_id)
           or r.commit not in (record.commit, record.last_green_commit) for r in runs):
        raise ValueError("agent evidence belongs to a different episode or commit")
    quarantine = report["outcome"] == "quarantine_proposal"
    if quarantine != (verdict.action == "quarantine_pr"):
        raise ValueError("agent proposal disagrees with the routing action")
    suspects = json.loads((folder/"suspects.json").read_text(encoding="utf-8")) if (folder/"suspects.json").exists() else None
    ranked = [s.commit for s in verdict.suspects or []]
    if suspects and ranked != [s["commit"] for s in suspects["suspects"]]:
        raise ValueError("agent suspect list disagrees with attribution output")
    extra = suspects["extra_runs"] if suspects else 0
    if extra not in (0, 1):
        raise ValueError("unsupported attribution execution count")
    prediction = Prediction(failure_id=record.failure_id, method="person_a_no_model",
        config_id=config_id, verdict=verdict.verdict, action="quarantine" if quarantine else "escalate",
        evidence=verdict.evidence, reason=verdict.missing_evidence or report["summary"], ranked_commits=ranked,
        cost=Cost(mode="fresh", reruns=len(runs)+extra, worker_compute_s=None, wall_s=None,
                  model_calls=0, cache_hits=0, spend_inr=0))
    metadata = dict(failure_id=record.failure_id, method=prediction.method, config_id=config_id,
        native_report_sha256=digest(folder/"agent_report.json"), record_sha256=digest(record_file),
        run_results_sha256=digest(folder/"run_results.jsonl"), run_count=len(runs),
        attribution_extra_runs=extra, last_green_commit=record.last_green_commit,
        parallel_runs=any(r.workers > 1 for r in runs),
        outcomes={o: sum(r.outcome == o for r in runs) for o in ("passed", "failed", "error", "skipped", "timeout")},
        last_green_outcomes=[r.outcome for r in runs if r.commit == record.last_green_commit],
        attribution_method=suspects["method"] if suspects else None,
        attribution_window=suspects["window"] if suspects else [],
        note="Model-free A agent. Coverage attribution adds one execution beyond the harness budget; wall and worker compute are unmeasured.")
    return prediction, metadata


def collect(folders: list[Path], records: list[Path], output: Path, source_commit: str, config_id: str) -> dict:
    if len(folders) != len(records) or not folders or not re.fullmatch(r"[0-9a-f]{40}", source_commit):
        raise ValueError("one input record per run and a full source SHA are required")
    loaded = [load_agent(folder, record, config_id) for folder, record in zip(folders, records, strict=True)]
    unique([p for p, _ in loaded], "failure_id")
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    for index, (folder, (prediction, metadata)) in enumerate(zip(folders, loaded, strict=True), 1):
        dest = output/f"run-{index:03d}"
        dest.mkdir()
        for name in ("agent_report.json", "suspects.json"):
            if (folder/name).exists():
                data = (folder/name).read_bytes()
                if re.search(rb"[A-Za-z]:[\\/]+Users[\\/]", data):
                    raise ValueError("native report contains a personal absolute path; keep it private")
                (dest/name).write_bytes(data)
        (dest/"prediction.json").write_text(prediction.model_dump_json(indent=2)+"\n", encoding="utf-8")
        metadata["prediction_sha256"] = digest(dest/"prediction.json")
        rows.append(metadata)
    write_jsonl(output/"predictions.jsonl", [p for p, _ in loaded])
    manifest = dict(source_commit=source_commit, native_format="person-a-agent", count=len(rows), runs=rows)
    (output/"collection.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", nargs="+", type=Path, required=True)
    parser.add_argument("--records", nargs="+", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--config-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(collect(args.runs, args.records, args.output, args.source_commit, args.config_id)))
