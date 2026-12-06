"""Score the A recheck offline against the original frozen constructed answers."""

import argparse
import json
from pathlib import Path

from eval.contracts import Answer, Prediction
from eval.io import digest, freeze, read_jsonl
from eval.reporting import write_report
from eval.scoring import score


def build(root: Path, answers_file: Path, private: Path) -> dict:
    if answers_file.resolve().is_relative_to(root.resolve()) or private.resolve().is_relative_to(root.resolve()):
        raise ValueError("answers/snapshots must stay outside the source checkout")
    output = root/"eval/results/person-a-recheck-v1"
    predictions_file = output/"no-model/predictions.jsonl"
    answers = read_jsonl(answers_file, Answer)
    predictions = read_jsonl(predictions_file, Prediction)
    result = score(answers, predictions)
    result.update(split="development", scope="Updated A model-free recheck of the original two correlated constructed controls",
                  provenance={"answers_sha256": digest(answers_file), "predictions_sha256": digest(predictions_file)})
    with (output/"person-a-score.json").open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
        file.write("\n")
    private.mkdir(parents=True, exist_ok=False)
    freeze([answers_file, predictions_file], private/"score-snapshot.json")
    previous = json.loads((root/"eval/results/controlled-development-v1/no-model-score.json").read_text(encoding="utf-8"))
    if previous["provenance"]["answers_sha256"] != result["provenance"]["answers_sha256"]:
        raise ValueError("old/new comparisons do not share the frozen answer cohort")
    write_report([previous, result], output/"report")
    summary = dict(source_commit="f20bd3dfc69ccb465f8253bc77ff0942fb90f295",
        requested_snapshot="b2f4aef", cases={p.failure_id: dict(verdict=p.verdict, action=p.action, reruns=p.cost.reruns) for p in predictions},
        eligible_constructed_regressions=2, independent_groups=1,
        old_unsafe_quarantines=previous["metrics"]["fqr"]["numerator"],
        new_unsafe_quarantines=result["metrics"]["fqr"]["numerator"],
        models="none", additional_sie_credits=0,
        limits=["Fresh E102 outcomes are stochastic; compare causal case identity, not equal random draws.",
                "Automated causal controls; independent human review remains pending.",
                "Two correlated development episodes do not establish population safety."])
    with (output/"summary.json").open("x", encoding="utf-8") as file:
        json.dump(summary, file, indent=2)
        file.write("\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--answers", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.root, args.answers, args.private)))
