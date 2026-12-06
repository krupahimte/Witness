"""Attempt the 15-case, one-repository fallback pilot; do not manufacture labels.

The repeat trigger is documented for C001 only. For other candidates it is a
bounded hypothesis probe, not an exhaustive search for their catalogue causes.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from eval.pilot import DETECTION_SHA, NODE, capture


def run(catalogue: Path, repo: Path, python: Path, private: Path, register: Path) -> None:
    rows = list(csv.DictReader(catalogue.open(encoding="utf-8", newline="")))
    if len({r["candidate_id"] for r in rows}) != len(rows):
        raise ValueError("duplicate candidate IDs")
    fields = ["candidate_id", "source_url", "repository", "sha", "node_id", "install_status",
              "collection_status", "control", "trigger", "signature_match", "evidence_path",
              "evidence_sha256", "status", "blocker"]
    register.parent.mkdir(parents=True, exist_ok=True)
    with register.open("x", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            candidate, node = row["candidate_id"], row["node_id"]
            location = private / candidate
            result = capture(repo, python, location, 3 if node == NODE else 1, node, candidate)
            controls = [e for e in result["executions"] if e["scenario"] == "control"]
            triggers = [e for e in result["executions"] if e["scenario"] == "trigger"]
            fmt = lambda executions: ";".join(
                "/".join(t["outcome"] for t in e["target_executions"]) or "no_target"
                for e in executions)
            known_signature = node == NODE and all(any(t["documented_assertion_seen"]
                for t in e["target_executions"]) for e in triggers)
            blockers = sorted({e["blocker"] for e in result["executions"] if e["blocker"]})
            status = "reproduced_pending_review" if known_signature else "unresolved"
            row_out = dict(candidate_id=candidate, source_url=row["source_url"],
                repository="spulec/freezegun", sha=DETECTION_SHA, node_id=node,
                install_status="installed", collection_status="target_observed" if
                all(e["target_executions"] for e in result["executions"]) else "target_missing",
                control=fmt(controls), trigger=fmt(triggers),
                signature_match="documented_assertion" if known_signature else "not_established",
                evidence_path=f"private:{candidate}/capture.json",
                evidence_sha256=hashlib.sha256((location/"capture.json").read_bytes()).hexdigest(),
                status=status, blocker=";".join(blockers) or (
                    "independent review required" if known_signature else "documented trigger/cause not established"))
            writer.writerow(row_out)
            file.flush()  # keep attempted and blocked entries even if later work fails
            print(f"{candidate}: {status}; control={fmt(controls)}; trigger={fmt(triggers)}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, default=Path("eval/candidates.csv"))
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--register", type=Path, required=True)
    args = parser.parse_args()
    run(args.catalogue, args.repo, args.python, args.private, args.register)
