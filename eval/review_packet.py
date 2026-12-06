"""Prepare private evidence-only review drafts, without reading predictions.

All answer drafts start unresolved/pending. The reviewer must inspect the raw
contrasts, record disagreements and sign decisions before any labels are frozen.
This public development pilot cannot be made blind retroactively.
"""

import argparse
import json
import shutil
from pathlib import Path

from eval.contracts import Answer, PairAnswer
from eval.io import digest, write_jsonl


def prepare(root: Path, output: Path) -> dict:
    root, output = root.resolve(), output.resolve()
    if output.is_relative_to(root):
        raise ValueError("review drafts must remain outside the checkout")
    output.mkdir(parents=True, exist_ok=False)
    shared_group = "freezegun-class-import-development-family"
    case = json.loads((root/"eval/cases/C001/observations.json").read_text(encoding="utf-8"))
    episode = json.loads((root/"eval/inputs/C001-source-assertion-v1/episode.jsonl").read_text(encoding="utf-8"))
    descriptions = [(episode["record"]["failure_id"], "C001", case["commit"], "natural", case["test_id"],
                     ["eval/cases/C001/observations.json", "eval/results/person-b-integration-v1/cleanup-counterfactual.json"])]
    for name in ("E101", "E102"):
        base = f"eval/results/controlled-development-v1/{name}"
        metadata = json.loads((root/base/"evidence-summary.json").read_text(encoding="utf-8"))
        descriptions.append((name, name, metadata["commit"], "constructed", metadata["test_id"],
                             [base+"/evidence-summary.json", base+"/product.patch"]))
    answers, evidence = [], []
    for failure_id, name, commit, origin, test, sources in descriptions:
        folder = output/name
        folder.mkdir()
        for relative in sources:
            file = root/relative
            shutil.copyfile(file, folder/file.name)
            evidence.append({"path": f"{name}/{file.name}", "sha256": digest(file)})
        answers.append(Answer(failure_id=failure_id, repo="spulec/freezegun", commit=commit,
            test_id=test, truth="unresolved", origin=origin, prior_flake_verified=False,
            group_id=shared_group, split="development", review_status="pending",
            evidence_ref=f"{name}/", source_urls=["https://github.com/spulec/freezegun/pull/407"],
            rationale="Await independent review of exact symptom, raw target records, matched controls and prior history."))
    write_jsonl(output/"answers.pending.jsonl", answers)
    pairs = [PairAnswer(pair_id=f"P{n:03d}", left_id=left.failure_id, right_id=right.failure_id,
                        truth="unresolved", reviewer="UNASSIGNED - NOT REVIEWED",
                        rationale="Compare mechanisms and targeted interventions; do not infer cause equality from wording or a broad fix.")
             for n, (left, right) in enumerate(((answers[0], answers[1]), (answers[0], answers[2]),
                                               (answers[1], answers[2])), 1)]
    write_jsonl(output/"pairs.pending.jsonl", pairs)
    (output/"evidence-hashes.json").write_text(json.dumps(evidence, indent=2)+"\n", encoding="utf-8")
    (output/"REVIEW.txt").write_text(
        "Evidence-only development review packet. No Witness predictions were read or copied.\n"
        "All answer and pair rows are UNRESOLVED drafts, not verified labels.\n"
        "Request the raw XML/log archive from C; summaries and hashes alone do not prove a cause.\n"
        "Check target identity, actual failing assertion/phase, passing controls, unchanged tests,\n"
        "product intervention/restoration, dependency parity, earlier flaky history and conflicting evidence.\n"
        "C001 cleanup exposes a different assertion; do not accept the old assertion in source context.\n"
        "E101/E102 are constructed and correlated, not natural or held-out.\n"
        "Record reviewer name, rationale, evidence, disagreements, exclusions and cause IDs.\n"
        "Leave unclear rows pending/unresolved. Validate Answer/PairAnswer before freezing.\n"
        "Keep this family in development; future held-out evaluation needs unseen independent groups.\n"
        "Do not open predictions until adjudication is recorded. Public prior exposure must be disclosed.\n"
        "Never give answer or pair drafts to an inference process.\n", encoding="utf-8")
    return {"answer_drafts": len(answers), "pair_drafts": len(pairs), "predictions_copied": 0,
            "verified_labels_created": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.root, args.output)))
