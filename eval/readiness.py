"""Build a current inventory without overwriting historical pilot attempts."""

import argparse
import csv
import json
from pathlib import Path


def build(root: Path, output: Path) -> dict:
    old = list(csv.DictReader((root/"eval/tripwire.csv").open(encoding="utf-8", newline="")))
    retries = json.loads((root/"eval/results/parameter-retry-v1/observations.json").read_text(encoding="utf-8"))
    retry_by_id = {row["candidate"]: row for row in retries}
    rows = []
    for row in old:
        retry = retry_by_id.get(row["candidate_id"])
        blocked = row["collection_status"] == "target_missing"
        if retry:
            blocked = any(e["blocker"] for e in retry["executions"])
        rows.append(dict(case_id=row["candidate_id"], origin="natural", independent_human_review=False,
            current_status="collection_blocked" if blocked else
                "reproduced_pending_review" if row["status"] == "reproduced_pending_review" else "unresolved",
            evidence="eval/results/parameter-retry-v1/observations.json" if retry else "eval/tripwire.csv",
            scope="public development convenience sample; not a verified-cause label"))
    constructed = ["E101", "E102"]
    if (root/"eval/results/attribution-v1/attribution-metrics.json").exists():
        constructed += ["M101", "M102"]
    for name in constructed:
        rows.append(dict(case_id=name, origin="constructed", independent_human_review=False,
            current_status="automated_matched_controls_passed_human_review_pending",
            evidence=(f"eval/results/attribution-v1/{name}/causal-controls.json" if name.startswith("M") else
                      f"eval/results/controlled-development-v1/{name}/evidence-summary.json"),
            scope="one correlated fault-injection group; not held-out"))
    result = dict(natural_candidates=len(old), constructed_cases=len(constructed),
        natural_reproduced_pending_review=sum(r["current_status"] == "reproduced_pending_review" for r in rows),
        natural_unresolved=sum(r["origin"] == "natural" and r["current_status"] == "unresolved" for r in rows),
        natural_collection_blocked=sum(r["current_status"] == "collection_blocked" for r in rows),
        independent_human_reviewed_labels=0, verified_natural_causes=0,
        constructed_independent_groups=1, natural_fqr=None,
        ready_for_development_demo=True, ready_for_held_out_claim=False,
        additional_sie_inference_requests=0, additional_sie_credits=0,
        remaining=["Independent human cause/pair adjudication and new independent natural cases.",
                   "Integrate the rechecked A behavior with B's current pipeline, then run the combined path; live guard/PR publication remains unmeasured.",
                   "Frozen unseen cohort and separately funded full-model comparisons; LLM-only remains optional and unexecuted."])
    output.mkdir(parents=True, exist_ok=False)
    with (output/"cases.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (output/"status.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.root, args.output)))
