"""Find and check a chat model on SIE for the agent's LLM.

  --list             GET /v1/models: the catalog, shown only for models that can
                     generate text. Reads a list; runs no model. The SDK does not
                     say whether it is billed (it says so only for the two below).
  --recommend TASK   POST /v1/recommend: documented "non-billable". An unknown
                     task family returns an error naming every family.
  --estimate MODEL   POST /v1/estimate for the agent's two real prompts:
                     documented "no credits consumed". Shows the hold per call.
  --check MODEL      LIVE, costs credits: sends each sample prompt once, runs
                     the same code checks triage uses (no guard calls), then
                     repeats both from the cache. Needs --max-spend.

On 2026-12-06 SIE recommended Qwen/Qwen3.5-4B (fast) and Qwen/Qwen3.8-27B-FP8
(best); both quoted about 300 credits held per call (an 8,192-token window).

  uv run --with sie-sdk==0.11.6 python -m witness.sie_models --estimate Qwen/Qwen3.5-4B
"""

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from witness.agent_llm import (
    MAX_TOKENS, PROMPT_VERSION, check_explanation, explain_prompt, parse_order, plan_prompt,
)
from witness.repro import Counts, Recipe
from witness.rules import load_rules
from witness.schemas import FailureRecord, Verdict
from witness.sie_chat import CACHE_DIR, ENDPOINT, CreditBudget, SieChat, chat_body

SAMPLE = FailureRecord(
    failure_id="sample", repo="example/shop", commit="a" * 40, last_green_commit="b" * 40,
    failed_at=datetime(2026, 12, 6, tzinfo=UTC), test_id="tests/test_cart.py::test_total",
    error_signature="AssertionError: assert 3 == 2", error_type="AssertionError",
    log_redacted="(sample)", infra_signal=False,
)
SAMPLE_VERDICT = Verdict(failure_id="sample", verdict="flake", evidence=["r1", "r2"],
                         pass_count=4, fail_count=2, action="quarantine_pr")


def sample_prompts() -> dict[str, list[dict[str, str]]]:
    recipe = Recipe(failure_id="sample", repo="example/shop", test_id=SAMPLE.test_id,
                    commit=SAMPLE.commit, last_green_commit=SAMPLE.last_green_commit,
                    verdict=SAMPLE_VERDICT, original_type="AssertionError",
                    original_location=None, control_note=None,
                    counts=[Counts(commit=SAMPLE.commit, axis="repeat", passed=4, matching=2)])
    rules = load_rules(Path("rules.yaml"))
    return {"plan_order": plan_prompt(SAMPLE, rules),
            "explain": explain_prompt(SAMPLE_VERDICT, recipe)}


def code_check(task: str, raw: str) -> str:
    """What triage would do with this answer."""
    try:
        if task == "plan_order":
            return f"USABLE: order {parse_order(raw)}"
        return f"USABLE: {check_explanation(raw, SAMPLE_VERDICT)!r}"
    except ValueError as error:
        return f"NOT USABLE, triage would fall back to code: {error}"


def live_check(client: Any, model: str, max_hold: int, max_spend: int,
               cache_dir: Path) -> int:
    budget = CreditBudget(max_spend)
    chat = SieChat(client, model, "unpinned", MAX_TOKENS, budget, max_hold,
                   PROMPT_VERSION, cache_dir)
    answers: dict[str, str | None] = {}
    for task, messages in sample_prompts().items():
        try:
            answers[task] = chat.complete(messages, task=task)
        except Exception as error:
            answers[task] = None
            print(f"{task}: no answer ({type(error).__name__}: {error})")
            continue
        record = chat.records[-1]
        print(f"{task}: raw {answers[task]!r}")
        print(f"  {code_check(task, answers[task])}")
        print(f"  finish_reason {record.get('finish_reason')!r}, usage "
              f"{json.dumps(record.get('usage'))}, charged {record.get('credits_debited')} "
              f"(quoted {record.get('quoted_credits')}), from cache: {record['from_cache']}")
        print(f"  served_model {record.get('served_model')!r}, request_id "
              f"{record.get('request_id')!r}, execution_revision {record.get('execution_revision')!r}")
    calls = budget.live_calls
    again = {task: (chat.complete(m, task=task) if answers[task] is not None else None)
             for task, m in sample_prompts().items()}
    cached = budget.live_calls == calls and again == answers
    print(f"second round served from cache with the same answers: {'yes' if cached else 'NO'}")
    print(f"live calls: {budget.live_calls}, credits charged: {budget.spent}")
    return 0 if cached and all(a is not None for a in answers.values()) else 1


def main(argv: list[str] | None = None, client: Any = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m witness.sie_models")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true")
    mode.add_argument("--recommend", metavar="TASK")
    mode.add_argument("--estimate", metavar="MODEL")
    mode.add_argument("--check", metavar="MODEL")
    parser.add_argument("--max-hold", type=int, default=200)
    parser.add_argument("--max-spend", type=int, help="required with --check")
    parser.add_argument("--cache-dir", type=Path, default=CACHE_DIR)
    options = parser.parse_args(argv)
    if options.check and options.max_spend is None:
        parser.error("--check spends credits, so --max-spend must be given")
    if client is None:
        from sie_sdk import SIEClient  # needs SIE_API_KEY
        client = SIEClient()
    if options.list:
        for info in client.list_models():
            if info.get("context_length"):  # None means the model cannot generate
                print(json.dumps({k: info.get(k) for k in (
                    "name", "state", "context_length", "max_output_tokens", "revision",
                    "release_date", "description")}))
        return 0
    if options.recommend:
        print(json.dumps(client.recommend(options.recommend), indent=2, default=str))
        return 0
    if options.check:
        return live_check(client, options.check, options.max_hold, options.max_spend,
                          options.cache_dir)
    for task, messages in sample_prompts().items():
        quote = client.estimate(ENDPOINT, chat_body(options.estimate, messages, MAX_TOKENS))
        print(f"{task}: at most {quote['estimated_credits']} credits held per call; "
              f"units {json.dumps(quote.get('unit_ceilings'))}; "
              f"rates {json.dumps(quote.get('applied_rates'))}")
    print("no credits used")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
