"""Command line: `python -m witness triage ...`.

--method is required and fixes which --backend is allowed:
  no_model_triage  --backend none
  sie_assisted     --backend sie (live, needs SIE_API_KEY and sie_sdk) or recorded
  rerun_all        --backend none; no infra shortcut, no models, rules.axis_order
A wrong pair, or --backend sie without a live backend, stops before any file
is written.
"""

import argparse
import json
from datetime import datetime
from pathlib import Path

from witness.extraction import Episode
from witness.recipe import (
    DEFAULT_QUARANTINE_POLICY,
    METHOD_SEMANTICS,
    real_runner,
    saved_runner,
    triage,
)
from witness.retrieval import HistoryItem
from witness.rules import load_rules
from witness.sie.backend import Backend, NullBackend
from witness.sie.factory import backend_from_env
from witness.sie.recorded import RecordedBackend

# Which --backend each --method allows.
METHOD_BACKENDS: dict[str, tuple[str, ...]] = {
    "no_model_triage": ("none",),
    "sie_assisted": ("sie", "recorded"),
    "rerun_all": ("none",),
}


def read_episode(path: Path, line: int) -> Episode:
    """Line numbers count from 1 and skip nothing, so they match an editor."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not 1 <= line <= len(lines):
        raise SystemExit(f"{path} has {len(lines)} line(s); asked for line {line}")
    return Episode.model_validate_json(lines[line - 1])


def read_history(path: Path) -> list[HistoryItem]:
    """JSON lines with failure_id, repo, test_id, failed_at (ISO or null), text."""
    items = []
    for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not text.strip():
            continue
        data = json.loads(text)
        when = data.get("failed_at")
        parsed = datetime.fromisoformat(when) if when else None
        if parsed is not None and parsed.tzinfo is None:
            raise SystemExit(f"{path} line {number}: failed_at needs a time zone")
        items.append(HistoryItem(
            failure_id=data["failure_id"], repo=data["repo"], test_id=data["test_id"],
            failed_at=parsed, text=data["text"],
        ))
    return items


def make_backend(name: str) -> tuple[Backend, str]:
    """The backend for --backend, and how triage.json describes it."""
    if name == "none":
        return NullBackend(), "NullBackend (no models)"
    if name == "recorded":
        return RecordedBackend(), "RecordedBackend (RECORDED SIE responses, not live)"
    backend = backend_from_env()
    if isinstance(backend, NullBackend):
        raise SystemExit("--backend sie needs SIE_API_KEY set and sie_sdk installed")
    return backend, f"{type(backend).__name__} (live SIE)"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m witness")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("triage", help="triage one failure episode")
    run.add_argument("--episode", type=Path, required=True)
    run.add_argument("--line", type=int, default=1)
    run.add_argument("--runs", type=Path, required=True, help="root folder for run dirs")
    run.add_argument("--config-id", required=True)
    run.add_argument("--method", required=True, choices=list(METHOD_SEMANTICS),
                     help="no_model_triage, sie_assisted or rerun_all")
    run.add_argument("--backend", choices=["none", "sie", "recorded"], default="none",
                     help="model backend; must match --method")
    run.add_argument("--quarantined", action="store_true",
                     help="evidence that the test is already quarantined")
    run.add_argument("--rules", type=Path, default=Path("rules.yaml"))
    run.add_argument("--history", type=Path)
    run.add_argument("--timeout", type=float, default=60.0, help="seconds per rerun")
    run.add_argument("--existing-quarantine", choices=["investigate", "no_reruns"],
                     default=DEFAULT_QUARANTINE_POLICY,
                     help="policy for a model 'existing_quarantine' route "
                          "(pending team decision)")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--repo-dir", type=Path)
    source.add_argument("--replay", type=Path, help="saved run dir to replay")
    run.add_argument("--python", type=Path, help="the target repo's Python")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.repo_dir is not None and args.python is None:
        parser.error("--repo-dir needs --python")
    if args.replay is not None and args.python is not None:
        parser.error("--python is only used with --repo-dir")
    allowed = METHOD_BACKENDS[args.method]
    if args.backend not in allowed:
        parser.error(f"--method {args.method} needs --backend "
                     f"{' or '.join(allowed)}, not {args.backend}")
    backend, backend_note = make_backend(args.backend)

    episode = read_episode(args.episode, args.line)
    record = episode.record
    rules = load_rules(args.rules)
    history = read_history(args.history) if args.history else []

    order = None
    if args.replay is not None:
        runner, order = saved_runner(args.replay, record.failure_id)
        mode = "replay"
    else:
        runner = real_runner(
            repo_dir=args.repo_dir, python=args.python, failure_id=record.failure_id,
            test_id=record.test_id, timeout_s=args.timeout,
        )
        mode = "fresh"

    args.runs.mkdir(parents=True, exist_ok=True)
    done = triage(
        record, rules=rules, runs_root=args.runs, runner=runner,
        config_id=args.config_id, mode=mode, backend=backend, history=history,
        method=args.method, rerun_all=args.method == "rerun_all",
        existing_quarantine=args.quarantined, quarantine_policy=args.existing_quarantine,
        order_override=order,
        extra={"input": {
            "episode_line": args.line, "execution_id": episode.execution_id,
            "extractor": episode.extractor, "redactor": episode.redactor,
            "replayed_from": args.replay.name if args.replay else None,
            "backend": backend_note, "quarantined": args.quarantined,
        }},
    )
    counts: dict[str, dict[str, int]] = {}
    recipe = json.loads((done.run_dir / "recipe.json").read_text(encoding="utf-8"))
    for row in recipe["counts"]:
        found = {k: v for k, v in row.items()
                 if k not in ("commit", "axis") and v}
        counts[f"{row['axis']}@{row['commit'][:8]}"] = found
    print(f"verdict: {done.verdict.verdict}  action: {done.prediction.action} "
          f"(engine: {done.verdict.action})")
    print(f"reason:  {done.prediction.reason}")
    print(f"route:   {done.triage['route']}  reruns: {done.prediction.cost.reruns}  "
          f"stop: {done.triage['stop_reason']}")
    for axis, found in counts.items():
        print(f"  {axis}: {found}")
    if done.triage["errors"]:
        print(f"model errors (conservative route taken): {len(done.triage['errors'])}")
    print(f"run dir: {done.run_dir}")
    return 0
