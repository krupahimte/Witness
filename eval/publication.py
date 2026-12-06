"""Offline integrity audit of published C artifacts; never runs inference.

Hashes establish artifact integrity, not independent truth. Optional PRIVATE
answer files permit a second, separate reproduction of every scored metric.
"""

import argparse
import json
from pathlib import Path

from eval.contracts import Answer, Prediction
from eval.io import digest, read_jsonl, unique
from eval.manifest import validate_manifest
from eval.scoring import score


def safe_path(root: Path, name: str) -> Path:
    path = (root/name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError("artifact path escapes the checkout")
    return path


def freeze_artifacts(root: Path, manifest: Path) -> dict:
    files = sorted(p for folder in ("eval/inputs", "eval/results", "docs/person-c", "output/pdf")
                   for p in (root/folder).rglob("*") if p.is_file())
    if not files:
        raise ValueError("no published artifacts")
    data = {"version": 1, "scope": "published inputs, outputs and handoffs; not a causal adjudication",
            "files": [{"path": p.relative_to(root).as_posix(), "sha256": digest(p)} for p in files]}
    manifest.parent.mkdir(parents=True, exist_ok=True)
    with manifest.open("x", encoding="utf-8", newline="\n") as output:
        json.dump(data, output, indent=2)
        output.write("\n")
    return data


def audit(root: Path, manifest: Path, answer_files: list[Path] = ()) -> dict:
    root = root.resolve()
    frozen = json.loads(manifest.read_text(encoding="utf-8"))
    if frozen.get("version") != 1 or not frozen.get("files"):
        raise ValueError("unsupported or empty artifact manifest")
    paths = [r["path"] for r in frozen["files"]]
    if len(paths) != len(set(paths)):
        raise ValueError("duplicate artifact paths")
    for row in frozen["files"]:
        if digest(safe_path(root, row["path"])) != row["sha256"]:
            raise ValueError(f"artifact changed: {row['path']}")
    native = 0
    for path in paths:
        if not path.endswith("/collection.json"):
            continue
        file = safe_path(root, path)
        collection = json.loads(file.read_text(encoding="utf-8"))
        predictions = read_jsonl(file.parent/"predictions.jsonl", Prediction)
        unique(predictions, "failure_id")
        if len(predictions) != collection["count"] or len(collection["runs"]) != collection["count"]:
            raise ValueError("native cohort count mismatch")
        for index, row in enumerate(collection["runs"], 1):
            original = file.parent/f"run-{index:03d}"/"prediction.json"
            prediction = Prediction.model_validate_json(original.read_text(encoding="utf-8"))
            if (digest(original) != row["prediction_sha256"]
                    or prediction.failure_id != row["failure_id"]
                    or prediction.failure_id != predictions[index-1].failure_id):
                raise ValueError("native prediction provenance mismatch")
            expected = prediction.model_copy(update={"cost": prediction.cost.model_copy(
                update={"worker_compute_s": None})}) if row["parallel_runs"] else prediction
            if predictions[index-1] != expected:
                raise ValueError("scorer transport changed the native prediction")
            if collection.get("native_format") == "person-a-agent":
                report_file = original.with_name("agent_report.json")
                if digest(report_file) != row["native_report_sha256"]:
                    raise ValueError("native A agent report changed")
                report = json.loads(report_file.read_text(encoding="utf-8"))
                verdict = report["verdict"]
                ranked = [s["commit"] for s in verdict.get("suspects") or []]
                route = "quarantine" if report["outcome"] == "quarantine_proposal" else "escalate"
                if ((report["failure_id"], verdict["verdict"], route, verdict["evidence"], ranked)
                        != (prediction.failure_id, prediction.verdict, prediction.action,
                            prediction.evidence, prediction.ranked_commits)):
                    raise ValueError("A's native report disagrees with the evaluation prediction")
            native += 1
    answers_by_hash = {}
    for file in answer_files:
        if file.resolve().is_relative_to(root):
            raise ValueError("private answers must be outside the checkout")
        answers = read_jsonl(file, Answer)
        validate_manifest(answers)
        answers_by_hash[digest(file)] = answers
    jsonl = {digest(safe_path(root, p)): safe_path(root, p) for p in paths if p.endswith(".jsonl")}
    reports = reproduced = 0
    for path in paths:
        if not path.endswith("-score.json"):
            continue
        report = json.loads(safe_path(root, path).read_text(encoding="utf-8"))
        if not report["reconciliation"]["complete"]:
            raise ValueError("published comparison has incomplete predictions")
        predictions_path = jsonl.get(report["provenance"]["predictions_sha256"])
        if predictions_path is None:
            raise ValueError("score refers to absent or changed predictions")
        predictions = read_jsonl(predictions_path, Prediction)
        if any((p.method, p.config_id) != (report["method"], report["config_id"]) for p in predictions):
            raise ValueError("score method/config disagrees with predictions")
        reports += 1
        if answer_files:
            answers = answers_by_hash.get(report["provenance"]["answers_sha256"])
            if answers is None:
                raise ValueError("private frozen answers missing for a published report")
            actual = score([a for a in answers if a.split == report["split"]], predictions)
            if any(report.get(key) != value for key, value in actual.items()):
                raise ValueError("score cannot be reproduced from the frozen answers")
            reproduced += 1
    attribution_methods = attribution_recomputed = 0
    for path in paths:
        if not path.endswith("/attribution-metrics.json"):
            continue
        file = safe_path(root, path)
        report = json.loads(file.read_text(encoding="utf-8"))
        rows_by_method = {}
        for method in report["methods"]:
            predictions_file = jsonl.get(method["predictions_sha256"])
            if predictions_file is None:
                raise ValueError("attribution metrics refer to missing rankings")
            predictions = read_jsonl(predictions_file, Prediction)
            if any(p.method != method["method"] for p in predictions):
                raise ValueError("attribution ranking method mismatch")
            rows_by_method[method["method"]] = {p.failure_id: p for p in predictions}
            attribution_methods += 1
            if answer_files:
                answers = answers_by_hash.get(report["answers_sha256"])
                if answers is None:
                    raise ValueError("private attribution answers missing")
                actual = score(answers, predictions)["metrics"]
                if (method["hit_at_1"] != actual["attribution_hit_at_1"]
                        or method["hit_at_3"] != actual["attribution_hit_at_3"]
                        or method["independent_groups"] != actual["independent_groups"]):
                    raise ValueError("attribution metrics cannot be reproduced")
                attribution_recomputed += 1
        for row in report["native"]:
            raw_file = file.parent/row["case_id"]/"attribution.json"
            if digest(raw_file) != row["original_attribution_sha256"]:
                raise ValueError("native attribution changed")
            raw = json.loads(raw_file.read_text(encoding="utf-8"))
            prediction = rows_by_method["person_a_attribution_only"][row["case_id"]]
            if ([s["commit"] for s in raw["suspects"]] != prediction.ranked_commits
                    or len(raw["window"]) != row["window"]
                    or len(raw["candidates"]) != row["positive_candidates"]):
                raise ValueError("native attribution disagrees with ranked predictions")
    return dict(status="passed", artifact_hashes=len(paths), native_predictions=native,
                score_provenance=reports, scores_recomputed=reproduced,
                attribution_rankings=attribution_methods, attribution_scores_recomputed=attribution_recomputed,
                inference_requests=0, limitation="Integrity is not independent human adjudication.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--answers", type=Path, action="append", default=[])
    args = parser.parse_args()
    try:
        if args.freeze:
            freeze_artifacts(args.root.resolve(), args.manifest)
        print(json.dumps(audit(args.root, args.manifest, args.answers)))
    except (ValueError, OSError, KeyError) as error:
        parser.exit(2, f"Publication audit stopped: {error}\n")
