"""Freeze component rankings, then score private culprit labels offline.

Unknown/escalate is a component-only sentinel, not an agent verdict. Only
attribution metrics are published; no classification or safety rates are claimed.
"""

import argparse
import json
import re
from pathlib import Path

from eval.contracts import Answer, Cost, Prediction
from witness.schemas import FailureRecord
from eval.io import digest, freeze, read_jsonl, write_jsonl
from eval.scoring import score


def build(root: Path, private: Path, output: Path, source_commit: str) -> dict:
    root, private, output = root.resolve(), private.resolve(), output.resolve()
    if private.is_relative_to(root):
        raise ValueError("attribution answers must stay outside inference/source checkouts")
    if not re.fullmatch(r"[a-f0-9]{40}", source_commit):
        raise ValueError("full Person A source commit required")
    output.mkdir(parents=True, exist_ok=False)
    predictions, newest, oldest, native = [], [], [], []
    for name in ("M101", "M102"):
        folder = private/name
        record = FailureRecord.model_validate_json((folder/"record.json").read_text(encoding="utf-8"))
        if not record.last_green_commit:
            raise ValueError("attribution needs the actual last green commit")
        result_file = folder/"attribution.json"
        result = json.loads(result_file.read_text(encoding="utf-8"))
        window = json.loads((root/f"eval/inputs/attribution-v2/{name}/window.json").read_text(encoding="utf-8"))
        if set(result["window"]) != set(window["commits"]) or len(result["window"]) != 5:
            raise ValueError("attribution used a different candidate window")
        ranked = [s["commit"] for s in result["suspects"]]
        if not set(ranked).issubset(result["window"]):
            raise ValueError("attribution invented a candidate commit")
        prediction = Prediction(failure_id=name, method="person_a_attribution_only",
            config_id="person-a-f20bd3d-attribution-coverage-v1", verdict="unknown", action="escalate",
            evidence=[], reason="Component-only ranking; no agent verdict investigation was run.",
            ranked_commits=ranked, cost=Cost(mode="fresh", reruns=result["extra_runs"], worker_compute_s=None,
                                           wall_s=None, model_calls=0, cache_hits=0, spend_inr=0))
        predictions.append(prediction)
        for method, order, destination in (("newest_commit", list(reversed(window["commits"])), newest),
                                          ("oldest_commit", window["commits"], oldest)):
            destination.append(prediction.model_copy(update={"method": method,
                "config_id": method+"-v1", "ranked_commits": order,
                "cost": Cost(mode="policy_only", reruns=0, model_calls=0, cache_hits=0, spend_inr=0)}))
        public = output/name
        public.mkdir()
        data = result_file.read_bytes()
        if re.search(rb"[A-Za-z]:[\\/]+Users[\\/]", data):
            raise ValueError("attribution report contains a personal absolute path")
        (public/"attribution.json").write_bytes(data)
        # Actual redacted record, not a cause or a culprit label, is shareable.
        destination = root/f"eval/inputs/attribution-v2/{name}/record.json"
        with destination.open("x", encoding="utf-8") as file:
            file.write(record.model_dump_json(indent=2)+"\n")
        native.append(dict(case_id=name, source_commit=source_commit, method=result["method"],
            original_attribution_sha256=digest(result_file), window=len(result["window"]),
            positive_candidates=len(result["candidates"]), coverage_runs=result["extra_runs"],
            last_green_commit=record.last_green_commit))
    method_rows = [("person-a", predictions), ("newest", newest), ("oldest", oldest)]
    for name, rows in method_rows:
        write_jsonl(output/f"{name}-predictions.jsonl", rows)
    # Rankings are sealed BEFORE opening the private answer key for grading.
    ranking_hashes = {name: digest(output/f"{name}-predictions.jsonl") for name, _ in method_rows}
    answer_file = private/"answers.jsonl"
    if digest(answer_file) != (private/"answers-before-inference.sha256").read_text().strip():
        raise ValueError("causal answers changed after inference began")
    answers = read_jsonl(answer_file, Answer)
    metrics = []
    for name, rows in method_rows:
        scored = score(answers, rows)
        m = scored["metrics"]
        metrics.append(dict(method=rows[0].method, cases=len(answers), independent_groups=m["independent_groups"],
            origin="constructed", hit_at_1=m["attribution_hit_at_1"], hit_at_3=m["attribution_hit_at_3"],
            predictions_sha256=ranking_hashes[name]))
        freeze([answer_file, output/f"{name}-predictions.jsonl"], private/f"{name}-ranking-snapshot.json")
    report = dict(source_commit=source_commit, scope="Attribution component only; two correlated constructed development cases",
        answers_sha256=digest(answer_file), native=native, methods=metrics, natural_cases=0,
        additional_sie_credits=0, classification_metrics="Not applicable to this component run",
        limits=["Five window commits include a harmless same-function distractor; positive candidate count is also reported.",
                "One related fault family, automated matched-control verification; human adjudication pending.",
                "No end-to-end agent decision, live reranker, natural attribution accuracy or population claim."])
    (output/"attribution-metrics.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.root, args.private, args.output, args.source_commit)))
