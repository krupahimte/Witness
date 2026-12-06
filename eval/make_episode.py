"""Use B's actual ingestion/extraction to prepare a controlled-case input.

Run with B's Python, in B's checkout. This script never opens an answer key.
Only the selected failed JUnit artifact, exact identity, commits and observed
UTC session time are passed from the independent capture step.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--xml", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--parent", required=True)
    parser.add_argument("--observed-at", required=True)
    parser.add_argument("--case-id", required=True)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.source.resolve()))
    from witness.ingestion.junit import read_report
    from witness.extraction import Episode, IdentityMapping, extract
    rows = read_report(args.xml.read_bytes(), repository="spulec/freezegun", commit=args.commit,
                       artifact_uri=f"controlled://{args.case_id}/original.xml")
    failed = [row for row in rows if row.outcome == "FAIL"]
    if len(failed) != 1:
        raise ValueError("one exact target call failure required")
    row = failed[0].model_copy(update={"timestamp": datetime.fromisoformat(args.observed_at)})
    mapping = IdentityMapping(identity=row.test_id,
        node_id="tests/test_class_import.py::test_import_after_start",
        evidence="Exact unparameterized target was the only selected node in this captured pytest process.")
    episode = extract(row, identity_map={row.test_id: mapping}, repo_root=str(args.repo_root.resolve()))
    if not isinstance(episode, Episode):
        raise ValueError("controlled observation could not be extracted")
    record = episode.record.model_copy(update={"failure_id": args.case_id, "last_green_commit": args.parent})
    episode = episode.model_copy(update={"record": record})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as file:
        file.write(episode.model_dump_json()+"\n")
    print(f"Prepared {args.case_id} through B's real ingestion/extraction.")


if __name__ == "__main__":
    main()
