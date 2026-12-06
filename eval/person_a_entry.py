"""Run A's public agent API externally, with no models and no private answers.

Use A's interpreter. A owns agent_report.json; B's collect.py is not used.
This adapter never creates a PR or calls a guard/LLM service.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--attribution", action="store_true")
    args = parser.parse_args()
    source = args.source.resolve()
    if (args.runs.resolve().is_relative_to(source)
            or args.runs.resolve().is_relative_to(Path(__file__).resolve().parents[1])):
        raise ValueError("native agent runs must remain outside both source checkouts")
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=source):
        raise ValueError("A's tracked source must be clean")
    os.environ.pop("SIE_API_KEY", None)
    sys.path.insert(0, str(source))
    from witness.agent import triage
    from witness.attribution import Target, attribute
    from witness.harness.runner import run_single_test
    from witness.rules import load_rules
    from witness.schemas import FailureRecord
    record = FailureRecord.model_validate_json(args.record.read_text(encoding="utf-8"))
    rules = load_rules(source/"rules.yaml")
    def run(setting, attempt, commit):
        return run_single_test(repo_dir=args.repo.resolve(), python=args.python.absolute(),
            failure_id=record.failure_id, commit=commit, test_id=record.test_id,
            attempt=attempt, setting=setting)
    def find(rec, log):
        return attribute(args.repo.resolve(), args.python.absolute(), Target.of(rec), rules, log)
    folder, report = triage(record, rules, args.runs.resolve(), run,
                            attributor=find if args.attribution else None)
    print(json.dumps({"run_dir": str(folder), "source_commit": subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=source, text=True).strip(),
        "verdict": report.verdict.verdict if report.verdict else None,
        "outcome": report.outcome, "models": "none"}))


if __name__ == "__main__":
    main()
