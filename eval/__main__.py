"""python -m eval --help. Inference/replay and private scoring are separate commands."""

import argparse
import json
import sys
from pathlib import Path

from eval.contracts import Answer, Observation, PairAnswer, PairPrediction, Prediction
from eval.io import digest, freeze, read_jsonl, unique, verify_snapshot, write_jsonl
from eval.manifest import assign_splits, validate_manifest
from eval.policies import METHODS, baseline, witness_replay
from eval.scoring import score


def save_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as file:
        json.dump(value, file, sort_keys=True, indent=2, allow_nan=False)
        file.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    predict = commands.add_parser("predict", help="label-free baselines or A's verdict replay")
    predict.add_argument("--inputs", type=Path, required=True)
    predict.add_argument("--method", choices=(*METHODS, "witness_replay"), required=True)
    predict.add_argument("--retry-cap", type=int, default=3)
    predict.add_argument("--rules", type=Path, default=Path("rules.yaml"))
    predict.add_argument("--output", type=Path, required=True)
    scoring = commands.add_parser("score", help="run offline after freezing predictions")
    scoring.add_argument("--answers", type=Path, required=True)
    scoring.add_argument("--predictions", type=Path, required=True)
    scoring.add_argument("--output", type=Path, required=True)
    scoring.add_argument("--allow-incomplete", action="store_true", help="diagnostics only, no rates")
    scoring.add_argument("--split", choices=("development", "test"), required=True)
    scoring.add_argument("--snapshot", type=Path, required=True)
    manifest = commands.add_parser("split", help="group before forming pairs; private output")
    manifest.add_argument("--answers", type=Path, required=True)
    manifest.add_argument("--seed", required=True)
    manifest.add_argument("--test-fraction", type=float, default=.25)
    manifest.add_argument("--output", type=Path, required=True)
    frozen = commands.add_parser("freeze", help="hash files before opening answers")
    frozen.add_argument("paths", nargs="+", type=Path)
    frozen.add_argument("--output", type=Path, required=True)
    report = commands.add_parser("report", help="aggregate-only tables and optional PNG charts")
    report.add_argument("scores", nargs="+", type=Path)
    report.add_argument("--output", type=Path, required=True)
    report.add_argument("--toy", action="store_true")
    pairs = commands.add_parser("pairs", help="private same-cause pair evaluation")
    pairs.add_argument("--answers", type=Path, required=True)
    pairs.add_argument("--pairs", type=Path, required=True)
    pairs.add_argument("--predictions", type=Path, required=True)
    pairs.add_argument("--threshold", type=float, required=True)
    pairs.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "predict":
            observations = read_jsonl(args.inputs, Observation)
            ids = [o.record.failure_id for o in observations]
            if len(ids) != len(set(ids)):
                raise ValueError("duplicate failure IDs in inputs")
            if args.method == "witness_replay":
                from witness.rules import load_rules
                rules = load_rules(args.rules)
                config = digest(args.rules)
                rows = [witness_replay(o, rules, config) for o in observations]
            else:
                rows = [baseline(o, args.method, args.retry_cap) for o in observations]
            write_jsonl(args.output, rows)
        elif args.command == "freeze":
            freeze(args.paths, args.output)
        elif args.command == "split":
            rows = assign_splits(read_jsonl(args.answers, Answer), args.seed, args.test_fraction)
            write_jsonl(args.output, rows)
        elif args.command == "score":
            # Require frozen predictions and a frozen manifest; the snapshot
            # stores hashes only and does not make labels inference-visible.
            verify_snapshot(args.snapshot, [args.answers, args.predictions])
            answers = read_jsonl(args.answers, Answer)
            validate_manifest(answers)  # validate across BOTH splits first
            selected = [a for a in answers if a.split == args.split]
            result = score(selected, read_jsonl(args.predictions, Prediction),
                           allow_incomplete=args.allow_incomplete)
            result["split"] = args.split
            result["provenance"] = {"answers_sha256": digest(args.answers),
                                    "predictions_sha256": digest(args.predictions)}
            save_json(args.output, result)
        elif args.command == "report":
            from eval.reporting import write_report
            reports = [json.loads(p.read_text(encoding="utf-8")) for p in args.scores]
            # Count equality alone cannot prove two methods saw the same cases.
            cohorts = {(r["provenance"]["answers_sha256"], r["split"]) for r in reports}
            if len(cohorts) != 1:
                raise ValueError("all methods must use the same frozen manifest and split")
            write_report(reports, args.output, toy=args.toy)
        elif args.command == "pairs":
            from eval.retrieval import score_pairs
            result = score_pairs(read_jsonl(args.answers, Answer), read_jsonl(args.pairs, PairAnswer),
                                 read_jsonl(args.predictions, PairPrediction), args.threshold)
            save_json(args.output, result)
    except (ValueError, OSError) as error:
        print(f"evaluation stopped: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
