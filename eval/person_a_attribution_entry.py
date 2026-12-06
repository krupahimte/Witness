"""Run A's attribution component on public record/Git inputs, never answers."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "record", "repo", "python", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    source = args.source.resolve()
    if (args.output.resolve().is_relative_to(source)
            or args.output.resolve().is_relative_to(Path(__file__).resolve().parents[1])
            or args.output.resolve().is_relative_to(args.repo.resolve())):
        raise ValueError("raw attribution output must remain outside source and candidate checkouts")
    os.environ.pop("SIE_API_KEY", None)
    sys.path.insert(0, str(source))
    from witness.attribution import Target, attribute
    from witness.rules import load_rules
    from witness.schemas import FailureRecord
    record = FailureRecord.model_validate_json(args.record.read_text(encoding="utf-8"))
    found = attribute(args.repo.resolve(), args.python.absolute(), Target.of(record), load_rules(source/"rules.yaml"))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as output:
        output.write(found.model_dump_json(indent=2)+"\n")
    print(json.dumps(dict(case=record.failure_id, source_commit=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=source, text=True).strip(), method=found.method,
        window=len(found.window), suspects=len(found.suspects), extra_runs=found.extra_runs, model_calls=0)))
