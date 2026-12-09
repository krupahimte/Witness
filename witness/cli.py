"""Command line: `python -m witness triage ...` and `python -m witness scan ...`.

--method is required and fixes which --backend is allowed:
  no_model_triage  --backend none
  sie_assisted     --backend sie (live) or recorded
  rerun_all        --backend none; no infra shortcut, no models, rules.axis_order
--backend sie also needs SIE_API_KEY, sie_sdk, --sie-max-credits N and
--sie-max-credits-per-request M. A wrong pair or a missing one stops before any
file is written.

`scan` checks out a repo at one ref, runs its tests once and triages up to
--max-failures failing tests, reusing ingestion, extraction, the infra rule and
A's harness. It takes the same --method / --backend / credit-cap flags as
`triage` (default no_model_triage, backend none; opt-in sie_assisted), checked
before anything is cloned or written. With --backend sie one budgeted backend
serves the whole scan, so --sie-max-credits caps the scan, not each test; the
ledger and provenance go to scan-details.json `sie`, and the cache to
--sie-cache (default <out>/sie-cache). sie_assisted with a rules file that sets
none of the slots scan uses is refused; some missing slots only warn. Exit codes:
  0  scan finished; summary.md and summary.json written (per-test errors listed);
     at least one failing test was triaged.
     Also when the JUnit report has no failing tests: the summary and the
     console say so
  2  bad arguments (argparse; --repo not owner/name or a GitHub https URL, ...)
  4  the target could not be prepared: clone, checkout or install failed
  5  pytest produced no readable JUnit XML
  6  a requested --test is not in the JUnit report
  7  tests failed but none of them could be triaged (every result is an error);
     summary.md, summary.json and scan-details.json are still written
"""

import argparse
import json
import shlex
import sys
from datetime import datetime
from pathlib import Path
from xml.etree.ElementTree import ParseError

from witness.concurrent_io import ConcurrentFileError, load_concurrent
from witness import infra
from witness.extraction import Episode, extract, junit_error_phase
from witness.harness.store import StoreError
from witness.ingestion import junit
from witness.ingestion.models import deduplicate, repository_slug
from witness.recipe import (
    DEFAULT_QUARANTINE_POLICY,
    METHOD_SEMANTICS,
    real_runner,
    saved_runner,
    triage,
)
from witness.retrieval import HistoryItem
from witness.rules import load_rules
from witness.scan.identity import IdentityReport, collect_node_ids, map_identities
from witness.scan.models import ScanError, ScanResult
from witness.scan.report import write_summary
from witness.scan.target import prepare_target, run_tests
from witness.schemas import FailureRecord
from witness.sie.backend import ModelCall
from witness.sie.factory import BackendError, complete_provenance, make_backend
from witness.sie.models import CLASSIFY, DECIDE, EMBED, RERANK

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


def _add_model_args(sub: argparse.ArgumentParser, *, method_required: bool) -> None:
    """--method, --backend and the SIE credit caps, shared by triage and scan."""
    sub.add_argument("--method", required=method_required, choices=list(METHOD_SEMANTICS),
                     default=None if method_required else "no_model_triage",
                     help="no_model_triage, sie_assisted or rerun_all"
                          + ("" if method_required else " (default no_model_triage)"))
    sub.add_argument("--backend", choices=["none", "sie", "recorded"], default="none",
                     help="model backend; must match --method")
    sub.add_argument("--sie-max-credits", type=float,
                     help="credit cap for this run; required with --backend sie")
    sub.add_argument("--sie-max-credits-per-request", type=float,
                     help="most credits one metered SIE request may cost (decide "
                          "sends one per text); required with --backend sie")


def _backend_from_args(args: argparse.Namespace, parser: argparse.ArgumentParser,
                       cache_dir: Path | None = None) -> tuple:
    """Check the method/backend pair and the caps, then build the backend.

    Every problem calls parser.error (exit 2) before anything is written.
    Returns (backend, provenance) from witness.sie.factory.make_backend.
    """
    allowed = METHOD_BACKENDS[args.method]
    if args.backend not in allowed:
        parser.error(f"--method {args.method} needs --backend "
                     f"{' or '.join(allowed)}, not {args.backend}")
    caps = (args.sie_max_credits, args.sie_max_credits_per_request)
    if args.backend == "sie" and None in caps:
        parser.error("--backend sie needs --sie-max-credits and --sie-max-credits-per-request")
    if args.backend != "sie" and caps != (None, None):
        parser.error("--sie-max-credits and --sie-max-credits-per-request are only "
                     "used with --backend sie")
    try:
        return make_backend(
            args.backend, max_credits=args.sie_max_credits,
            max_credits_per_request=args.sie_max_credits_per_request,
            cache_dir=cache_dir)
    except BackendError as error:
        parser.error(str(error))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m witness")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("triage", help="triage one failure episode")
    run.add_argument("--episode", type=Path, required=True)
    run.add_argument("--line", type=int, default=1)
    run.add_argument("--runs", type=Path, required=True, help="root folder for run dirs")
    run.add_argument("--config-id", required=True)
    _add_model_args(run, method_required=True)
    run.add_argument("--quarantined", action="store_true",
                     help="evidence that the test is already quarantined")
    run.add_argument("--rules", type=Path, default=Path("rules.yaml"))
    run.add_argument("--history", type=Path)
    run.add_argument("--concurrent", type=Path,
                     help="JSON lines of other failures, for the infra rule "
                          "(format: docs/infra-rule.md)")
    run.add_argument("--timeout", type=float, default=60.0, help="seconds per rerun")
    run.add_argument("--existing-quarantine", choices=["investigate", "no_reruns"],
                     default=DEFAULT_QUARANTINE_POLICY,
                     help="policy for a model 'existing_quarantine' route "
                          "(pending team decision)")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--repo-dir", type=Path)
    source.add_argument("--replay", type=Path, help="saved run dir to replay")
    run.add_argument("--python", type=Path, help="the target repo's Python")

    scan = commands.add_parser(
        "scan", help="run a repo's tests at one ref and triage the failures")
    scan.add_argument("--repo", required=True,
                      help="GitHub owner/name or https://github.com/owner/name")
    scan.add_argument("--ref", required=True, help="commit sha, tag or branch to scan")
    scan.add_argument("--last-good", help="known good ancestor commit; without it "
                                          "flake cannot be concluded (D47)")
    scan.add_argument("--test", action="append", default=[], metavar="NODE_ID",
                      help="pytest node id to run; repeatable (default: whole suite)")
    scan.add_argument("--install", help="install command, split like a shell line "
                                        "but run without a shell")
    scan.add_argument("--max-failures", type=int, default=3,
                      help="most failing tests to triage (default 3)")
    scan.add_argument("--out", type=Path, required=True, help="new folder for this scan")
    scan.add_argument("--rules", type=Path, default=Path("rules.yaml"),
                      help="rules file; use rules-sie.yaml with --method sie_assisted")
    scan.add_argument("--timeout", type=float, default=60.0, help="seconds per rerun")
    _add_model_args(scan, method_required=False)
    scan.add_argument("--sie-cache", type=Path,
                      help="SIE response cache folder (default: <out>/sie-cache); "
                           "only used with --backend sie")
    return parser


def _missing_inputs(args: argparse.Namespace) -> list[str]:
    """Input files and folders that do not exist, as 'flag path' strings."""
    wanted = [("--episode", args.episode, Path.is_file), ("--rules", args.rules, Path.is_file),
              ("--history", args.history, Path.is_file),
              ("--concurrent", args.concurrent, Path.is_file),
              ("--replay", args.replay, Path.is_dir)]
    return [f"{flag} {path}" for flag, path, exists in wanted
            if path is not None and not exists(path)]


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "scan":
        return scan(args, parser)
    if not args.config_id.strip():
        parser.error("--config-id must not be empty")
    if missing := _missing_inputs(args):
        raise SystemExit(f"error: not found: {', '.join(missing)}")
    if args.repo_dir is not None and args.python is None:
        parser.error("--repo-dir needs --python")
    if args.replay is not None and args.python is not None:
        parser.error("--python is only used with --repo-dir")
    backend, provenance = _backend_from_args(args, parser)

    try:
        episode = read_episode(args.episode, args.line)
        rules = load_rules(args.rules)
        history = read_history(args.history) if args.history else []
    except OSError as error:
        raise SystemExit(f"error: cannot read {error.filename}: {error.strerror}") from None
    record = episode.record
    try:
        concurrent = load_concurrent(args.concurrent) if args.concurrent else []
    except ConcurrentFileError as error:
        raise SystemExit(f"error: {error}") from None

    order = None
    if args.replay is not None:
        try:
            runner, order = saved_runner(args.replay, record.failure_id)
        except (OSError, StoreError) as error:
            raise SystemExit(f"error: cannot replay {args.replay}: {error}") from None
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
        concurrent=concurrent,
        method=args.method, rerun_all=args.method == "rerun_all",
        skip_models=args.method == "no_model_triage",
        existing_quarantine=args.quarantined, quarantine_policy=args.existing_quarantine,
        order_override=order, provenance=provenance,
        extra={"input": {
            "episode_line": args.line, "execution_id": episode.execution_id,
            "extractor": episode.extractor, "redactor": episode.redactor,
            "replayed_from": args.replay.name if args.replay else None,
            "concurrent_file": str(args.concurrent) if args.concurrent else None,
            "concurrent_count": len(concurrent),
            "backend": args.backend, "quarantined": args.quarantined,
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


# ---- scan ----------------------------------------------------------------------

SCAN_CONFIG_ID = "scan"
# The model slots scan's triage can call. pii is not called (extraction uses no
# backend); embed and rerank only run when there is earlier history, and scan
# passes none, so in practice a scan spends on classify and decide only.
SCAN_SLOTS = (CLASSIFY, DECIDE, EMBED, RERANK)
NO_LAST_GOOD = ("note: no --last-good given: flake cannot be concluded without a known "
                "good commit (D47); intermittent failures can at best be unknown/escalate")


def _say(message: str) -> None:
    print(message, file=sys.stderr)


def _node_id(record, identities) -> str | None:
    if record.identity_kind == "pytest_node_id":
        return record.test_id
    mapping = identities.mappings.get(record.test_id)
    return mapping.node_id if mapping else None


def _requested_found(requested: str, node_ids: list[str]) -> bool:
    """An exact node id, or a file / class prefix that selects at least one."""
    return any(n == requested or n.startswith(requested + "::")
               or n.startswith(requested + "[") for n in node_ids)


def _scan_axis_counts(run_dir: Path) -> dict[str, dict[str, int]]:
    """axis@commit -> outcome counts from recipe.json; zeros are measured, kept."""
    recipe = json.loads((run_dir / "recipe.json").read_text(encoding="utf-8"))
    return {f"{row['axis']}@{row['commit'][:8]}":
            {k: v for k, v in row.items() if k not in ("commit", "axis")}
            for row in recipe["counts"]}


def _enclosing_git_repo(path: Path) -> Path | None:
    """The nearest folder at or above path that holds .git, or None."""
    path = Path(path).resolve()
    return next((p for p in (path, *path.parents) if (p / ".git").exists()), None)


def _relative(path: Path | None, out: Path) -> str | None:
    if path is None:
        return None
    try:
        return Path(path).resolve().relative_to(out.resolve()).as_posix()
    except ValueError:
        return None


def scan(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """`python -m witness scan`: see the module docstring for the exit codes."""
    try:
        slug = repository_slug(args.repo)
    except ValueError:
        parser.error("--repo must be owner/name or https://github.com/owner/name "
                     "(local folders are not supported by scan)")
    if args.max_failures < 1:
        parser.error("--max-failures must be at least 1")
    install = None
    if args.install is not None:
        try:
            install = shlex.split(args.install)
        except ValueError as error:
            parser.error(f"--install cannot be split: {error}")
        if not install:
            parser.error("--install is empty")
    if not args.rules.is_file():
        raise SystemExit(f"error: not found: --rules {args.rules}")
    rules = load_rules(args.rules)
    out = args.out
    if args.sie_cache is not None and args.backend != "sie":
        parser.error("--sie-cache is only used with --backend sie")
    cache_dir = (args.sie_cache if args.sie_cache is not None else out / "sie-cache"
                 ) if args.backend == "sie" else None
    # One backend for the whole scan: with --backend sie its credit cap is shared
    # by every failing test, not reset per test.
    backend, provenance = _backend_from_args(args, parser, cache_dir=cache_dir)
    missing_slots = None
    if args.method == "sie_assisted":
        missing_slots = [s for s in SCAN_SLOTS if not rules.models.get(s)]
        if len(missing_slots) == len(SCAN_SLOTS):
            parser.error(f"--method sie_assisted but {args.rules} sets none of the model "
                         f"slots scan uses ({', '.join(SCAN_SLOTS)}); pass "
                         "--rules rules-sie.yaml or a rules file with models set")
        if missing_slots:
            _say(f"warning: {args.rules} sets no model for {', '.join(missing_slots)}; "
                 "those steps take the conservative route")
    ledger = getattr(backend, "ledger", None)
    if not isinstance(ledger, list):
        ledger = None
    all_calls: list[ModelCall] = []

    def run_info() -> dict:
        """Method, backend and credits for the whole scan (scan-details and summary)."""
        done = complete_provenance(provenance, backend, all_calls, rules.models)
        return {
            "method": args.method, "backend": args.backend,
            "max_credits": provenance.get("max_credits"),
            "max_credits_per_request": provenance.get("max_credits_per_request"),
            "credits_used": done["credits_used"],
            "credits_unknown": bool(getattr(backend, "credits_unknown", False)),
            "cap_reached": (None if ledger is None
                            else any(entry["refused"] for entry in ledger)),
            "cache_dir": provenance.get("cache_dir"),
            "cache_hits": sum(1 for call in all_calls if call.cached),
            "model_calls": len(all_calls),
            "missing_slots": missing_slots,
            "provenance": done,
            "ledger": None if ledger is None else list(ledger),
        }

    def summary_info() -> dict:
        return {k: v for k, v in run_info().items() if k not in ("provenance", "ledger")}
    if args.last_good is None:
        _say(NO_LAST_GOOD)
    if (enclosing := _enclosing_git_repo(out)) is not None:
        _say(f"warning: --out {out} is inside the git repository {enclosing}. Witness pins "
             "pytest's rootdir and config to the checkout, but a folder outside any "
             "repository is safer")

    try:
        target = prepare_target(args.repo, args.ref, out, install_cmd=install,
                                last_good=args.last_good)
    except ScanError as error:
        _say(f"error: could not prepare {args.repo} at {args.ref}: {error}")
        return 4
    try:
        report_xml = run_tests(target, out, tests=args.test or None)
        records = deduplicate(junit.read_report(
            report_xml.read_bytes(), repository=slug, artifact_uri="junit.xml",
            commit=target.ref_sha))
    except ScanError as error:
        _say(f"error: {error}")
        return 5
    except (OSError, ValueError, ParseError) as error:
        _say(f"error: unreadable JUnit report: {error}")
        return 5

    def is_failure(record) -> bool:
        return record.outcome == "FAIL" or junit_error_phase(record) is not None

    failing = [r for r in records if is_failure(r)]
    to_map = records if args.test else failing
    collection = None
    if any(r.identity_kind == "junit" for r in to_map):
        collection = collect_node_ids(target, out, args.test or None)
    identities = (IdentityReport() if collection is None else
                  map_identities(to_map, collection, target.repo_dir, target.ref_sha))
    details: dict = {
        "schema_version": 1, "repo": slug, "ref_sha": target.ref_sha,
        "last_good_sha": target.last_good_sha, "method": args.method,
        "backend": args.backend, "sie": None,
        "max_failures": args.max_failures, "requested_tests": args.test,
        "collection": None if collection is None else {
            "note": collection.note, "exit_status": collection.exit_status,
            "node_ids": len(collection.node_ids or [])},
        "identity_mapping": identities.rows, "tests": [],
    }
    details_path = out / "scan-details.json"

    def save_details() -> None:
        details["sie"] = run_info()
        details_path.write_text(json.dumps(details, indent=2, ensure_ascii=False) + "\n",
                                encoding="utf-8", newline="\n")

    known = [n for r in to_map if (n := _node_id(r, identities))]
    missing = [t for t in args.test if not _requested_found(t, known)]
    if missing:
        save_details()
        _say(f"error: requested test not found in the JUnit report: {', '.join(missing)}"
             f" (identity mapping: {details_path.name})")
        return 6

    summary_args = dict(repo=target.repo, ref=target.ref_sha, last_good=target.last_good_sha)
    if not failing:
        save_details()
        write_summary([], out, **summary_args, run_info=summary_info())
        _say(f"no failing tests in the JUnit report ({len(records)} test(s) ran); "
             "nothing to triage")
        return 0

    episodes: list[tuple] = []  # (junit record, Episode or Blocked)
    for record in failing:
        episodes.append((record, extract(record, identity_map=identities.mappings,
                                         repo_root=str(target.repo_dir))))
    concurrent = [infra.concurrent_from_record(e.record) for _, e in episodes
                  if isinstance(e, Episode)]
    test_of = {e.record.failure_id: e.record.test_id for _, e in episodes
               if isinstance(e, Episode)}

    results: list[ScanResult] = []
    for index, (record, found) in enumerate(episodes):
        test_id = _node_id(record, identities) or record.test_id
        entry: dict = {"test_id": test_id, "junit_identity": record.test_id,
                       "triaged": False, "infra": None, "run_dir": None, "error": None,
                       "route": None, "model_errors": None, "ledger_range": None,
                       "credits_used_after": None}
        details["tests"].append(entry)
        error = None
        if index >= args.max_failures:
            error = f"not triaged: over --max-failures {args.max_failures}"
        elif not isinstance(found, Episode):
            reasons = list(found.reasons)
            if record.test_id in identities.problems:
                reasons = [identities.problems[record.test_id]] + [
                    r for r in reasons if "no reviewed mapping" not in r]
            error = "not triaged: " + "; ".join(reasons)
        if error is not None:
            entry["error"] = error
            results.append(ScanResult(test_id, None, None, None, {}, None, error))
            continue
        failure = found.record
        if target.last_good_sha is not None:
            failure = FailureRecord.model_validate(
                failure.model_dump() | {"last_green_commit": target.last_good_sha})
        start = None if ledger is None else len(ledger)

        def close_ledger() -> None:
            # This test's entries in the scan-wide ledger; triage.json holds the
            # ledger as it stood after this test (cumulative over the scan).
            if ledger is not None:
                entry["ledger_range"] = [start, len(ledger)]
                entry["credits_used_after"] = (
                    None if backend.credits_unknown else backend.credits_used)

        try:
            runner = real_runner(repo_dir=target.repo_dir, python=target.python,
                                 failure_id=failure.failure_id, test_id=failure.test_id,
                                 timeout_s=args.timeout)
            done = triage(
                failure, rules=rules, runs_root=out / "runs", runner=runner,
                config_id=SCAN_CONFIG_ID, mode="fresh", backend=backend,
                concurrent=concurrent, method=args.method,
                rerun_all=args.method == "rerun_all",
                skip_models=args.method == "no_model_triage",
                provenance=provenance,
                extra={"input": {"source": "scan", "execution_id": found.execution_id,
                                 "extractor": found.extractor, "redactor": found.redactor,
                                 "identity_source": found.identity_source,
                                 "identity_evidence": found.identity_evidence,
                                 "concurrent_count": len(concurrent),
                                 "backend": args.backend}},
            )
            all_calls.extend(ModelCall(**call) for call in done.triage["model_calls"])
            counts = _scan_axis_counts(done.run_dir)
        except Exception as problem:  # noqa: BLE001 - one test's failure is reported, not fatal
            close_ledger()
            error = f"triage failed: {type(problem).__name__}: {problem}"
            entry["error"] = error
            results.append(ScanResult(test_id, None, None, None, {}, None, error))
            continue
        close_ledger()
        evidence = done.triage["infra"]
        entry |= {"route": done.triage["route"], "model_errors": len(done.triage["errors"]),
                  "triaged": True, "run_dir": _relative(done.run_dir, out), "infra": {
            "signal": evidence["signal"], "reasons": evidence["reasons"],
            "corroborating_test_ids": sorted(
                test_of.get(i, i) for i in evidence["corroborating_ids"])}}
        results.append(ScanResult(test_id, done.verdict.verdict, done.verdict.action,
                                  done.prediction.reason, counts, done.run_dir, None))

    save_details()
    md, _ = write_summary(results, out, **summary_args, run_info=summary_info())
    for result, entry in zip(results, details["tests"]):
        if result.error is not None:
            print(f"{result.test_id}: {result.error}")
            continue
        print(f"{result.test_id}: {result.verdict} / {result.action}: {result.reason}")
        if entry["infra"]["signal"]:
            ids = entry["infra"]["corroborating_test_ids"]
            print("  infra rule fired" + (f"; corroborated by {', '.join(ids)}" if ids else ""))
    info = details["sie"]
    if args.backend == "sie":
        used = "unknown" if info["credits_used"] is None else f"{info['credits_used']:g}"
        print(f"method: {args.method}  backend: sie  credits: {used} / "
              f"{info['max_credits']:g}  model calls: {info['model_calls']}  "
              f"cache hits: {info['cache_hits']}"
              + ("  (cap reached: later calls refused)" if info["cap_reached"] else ""))
    else:
        print(f"method: {args.method}  backend: {args.backend}")
    print(f"summary: {md}")
    if all(result.error is not None for result in results):
        _say(f"error: {len(results)} failing test(s), none could be triaged; "
             f"see {md} and {details_path.name}")
        return 7
    return 0
