"""Extract B observations while keeping UNKNOWN/error rows explicitly blocked.

Run with B's interpreter. This evaluation adapter does not change B's source
or execution IDs, and does not import eval contracts, private labels or models.
"""

import argparse
import json
import os
import sys
from pathlib import Path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--identity-map", type=Path)
    parser.add_argument("--repo-root")
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if output.is_relative_to(source) or output.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("raw extraction output must stay outside both source checkouts")
    os.environ.pop("SIE_API_KEY", None)
    sys.path.insert(0, str(source))
    from witness.extraction import Episode, extract, load_identity_map
    from witness.ingestion.models import TestExecutionRecord
    identity_map = load_identity_map(args.identity_map) if args.identity_map else None
    episodes, blocked, history, total = [], [], [], 0
    for line in args.observations.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = TestExecutionRecord.model_validate_json(line)
        total += 1
        if row.outcome in ("FAIL", "UNKNOWN") or row.source_metadata.get("xml_status") == "error":
            value = extract(row, identity_map=identity_map, repo_root=args.repo_root)
            (episodes if isinstance(value, Episode) else blocked).append(value)
        else:
            history.append(row.execution_id)
    audit = dict(observations=total, episodes=len(episodes), blocked=len(blocked),
                 history=len(history), reconciled=total == len(episodes)+len(blocked)+len(history),
                 ids_regenerated=False, scope="B extraction API; UNKNOWN/error rows are retained, not skipped")
    output.mkdir(parents=True, exist_ok=False)
    for name, rows in (("episodes.jsonl", episodes), ("blocked.jsonl", blocked)):
        (output/name).write_text("".join(row.model_dump_json()+"\n" for row in rows), encoding="utf-8")
    (output/"history-execution-ids.json").write_text(json.dumps(history, indent=2)+"\n", encoding="utf-8")
    (output/"extraction-audit.json").write_text(json.dumps(audit, indent=2)+"\n", encoding="utf-8")
    print(json.dumps(audit))
