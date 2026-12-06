"""Run B's public triage API in B's checkout with a capped live SIE backend.

This external evaluation adapter changes no Person B source. It deliberately
imports no eval contracts or answer keys into the inference process. Only
public/redacted episode input and private runtime credentials are accepted.
"""

import argparse
import dataclasses
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--key-file", type=Path, required=True)
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--max-credits", type=float, default=20)
    parser.add_argument("--max-requests", type=int, default=5)
    parser.add_argument("--cache-only", action="store_true")
    parser.add_argument("--smoke-output", type=Path)
    parser.add_argument("--retrieval-smoke-output", type=Path)
    options, remainder = parser.parse_known_args()
    source = options.source.resolve()
    if subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=source):
        raise ValueError("Person B tracked source must be clean")
    source_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
    sys.path.insert(0, str(source))
    spec = importlib.util.spec_from_file_location("trial_budget", Path(__file__).with_name("sie_budget.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    os.environ["SIE_API_KEY"] = module.read_key_file(options.key_file)
    from sie_sdk import SIEClient
    from witness.sie.cache import CachedBackend
    from witness.sie.client import SIEBackend
    budget = module.TrialBudget(options.ledger, options.max_credits, options.max_requests)
    sdk = SIEClient(connect_timeout_s=10, read_timeout_s=60)
    budget.attach(sdk, cache_only=options.cache_only)
    backend = CachedBackend(SIEBackend(client=sdk), options.cache)
    try:
        if options.retrieval_smoke_output:
            stages = []
            for task, model in (("embed", "Qwen/Qwen3-Embedding-4B"),
                                ("rerank", "Qwen/Qwen3-Reranker-0.6B")):
                try:
                    if task == "embed":
                        rows, call = backend.embed(model, ["cache failure", "network failure"])
                        again, cached = backend.embed(model, ["cache failure", "network failure"])
                        stages.append({"task": task, "status": "passed", "shape": [len(rows), len(rows[0])],
                                       "cache_verified": cached.cached and rows == again,
                                       "calls": [dataclasses.asdict(call), dataclasses.asdict(cached)]})
                    else:
                        rows, call = backend.rerank(model, "cache failure", ["cache failure", "network failure"])
                        stages.append({"task": task, "status": "passed", "score_count": len(rows),
                                       "calls": [dataclasses.asdict(call)]})
                except Exception as error:
                    stages.append({"task": task, "status": "unavailable", "error_class": type(error).__name__,
                                   "error_summary": str(error).replace(os.environ["SIE_API_KEY"], "<redacted>")[:200]
                                   if type(error).__name__ == "ModelUnavailable" else None})
            result = {"source_commit": source_sha, "scope": "synthetic API-shape smoke, not retrieval accuracy",
                      "stages": stages, "budget": budget.data}
            with options.retrieval_smoke_output.open("x", encoding="utf-8") as file:
                json.dump(result, file, indent=2)
                file.write("\n")
            print(json.dumps({"stages": [{"task": s["task"], "status": s["status"]} for s in stages],
                              "total_credit_liability": str(budget.reserved),
                              "inference_requests": len(budget.data["reservations"])}))
            return 0
        if options.smoke_output:
            # Synthetic text only. No real log or private label leaves the box.
            calls = []
            status = "failed"
            error_class = None
            error_summary = None
            try:
                text = "demo@example.invalid"
                first, call = backend.extract("superlinked/pii-redact", [text])
                calls.append(dataclasses.asdict(call))
                second, call = backend.extract("superlinked/pii-redact", [text])
                calls.append(dataclasses.asdict(call))
                status = "passed" if first == second and calls[1]["cached"] else "cache_not_verified"
            except Exception as error:
                error_class = type(error).__name__  # exception strings may carry transport data
                # B's ModelUnavailable messages contain only a failure class or
                # validation reason. Still strip the exact credential defensively.
                if error_class == "ModelUnavailable":
                    error_summary = str(error).replace(os.environ["SIE_API_KEY"], "<redacted>")[:250]
            result = {"status": status, "error_class": error_class,
                      "error_summary": error_summary,
                      "source_commit": source_sha, "sdk_version": "0.11.6", "calls": calls,
                      "budget": budget.data}
            options.smoke_output.parent.mkdir(parents=True, exist_ok=True)
            with options.smoke_output.open("x", encoding="utf-8") as file:
                json.dump(result, file, indent=2)
                file.write("\n")
            print(json.dumps({"status": status, "error_class": error_class,
                              "error_summary": error_summary,
                              "reservations": len(budget.data["reservations"]),
                              "quoted_credit_ceiling": str(budget.reserved)}))
            return 0 if status == "passed" else 1

        from witness.cli import build_parser, read_episode, read_history
        from witness.recipe import real_runner, saved_runner, triage
        from witness.rules import load_rules
        args = build_parser().parse_args(remainder)
        if args.repo_dir is not None and args.python is None:
            raise ValueError("fresh triage needs target Python")
        episode = read_episode(args.episode, args.line)
        rules = load_rules(args.rules)
        history = read_history(args.history) if args.history else []
        order = None
        if args.replay:
            runner, order = saved_runner(args.replay, episode.record.failure_id)
            mode = "replay"
        else:
            runner = real_runner(repo_dir=args.repo_dir.resolve(), python=args.python.absolute(),
                                 failure_id=episode.record.failure_id, test_id=episode.record.test_id,
                                 timeout_s=args.timeout)
            mode = "fresh"
        done = triage(episode.record, rules=rules, runs_root=args.runs, runner=runner,
                      config_id=args.config_id, mode=mode, backend=backend, history=history,
                      method=args.method, quarantine_policy=args.existing_quarantine,
                      order_override=order, extra={"input": {
                          "backend": "CachedBackend(SIEBackend), evaluation adapter",
                          "source_commit": source_sha,
                          "execution_id": episode.execution_id,
                          "budget_ledger": options.ledger.name,
                          "cache_only": options.cache_only,
                      }})
        print(json.dumps({"run_dir": str(done.run_dir), "verdict": done.prediction.verdict,
                          "action": done.prediction.action, "model_calls": done.prediction.cost.model_calls,
                          "reservations_total": len(budget.data["reservations"]),
                          "quoted_credit_ceiling": str(budget.reserved)}))
        return 0
    finally:
        sdk.close()
        os.environ.pop("SIE_API_KEY", None)


if __name__ == "__main__":
    raise SystemExit(main())
