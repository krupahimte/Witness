"""One SIE chat model behind a free quote, a cache and credit limits.

Shared by Qwen3Guard (witness/guard/sie_guard.py) and the agent's LLM
(witness/agent_llm.py), so both draw on one spend limit per run.

Call shape, read from the sie-sdk 0.11.6 source and confirmed live on
2026-12-06:
  client.estimate("/v1/chat/completions", body)  -> free quote, no dispatch
  client.chat_completions(model, messages, ...)  -> POST /v1/chat/completions
  reply["choices"][0]["message"]["content"]      -> the model's text
  reply["request"]["credits_debited"]            -> what was charged

Credits (D56). SIE holds a fixed amount while a call runs (the model's whole
context window) and then charges only what was used:
  max_hold  - refuse if a quote is above this (catches a price change)
  max_spend - refuse new calls once this many credits were charged. A call is
              never stopped halfway, so the total can pass max_spend by at most
              one call's charge, which is never more than its quote.
Every answer is cached on disk, keyed by model, revision, the exact request
body and a version string, so the same call is never paid for twice.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ENDPOINT = "/v1/chat/completions"
CACHE_DIR = Path("runs") / "sie-cache"


class CreditLimit(RuntimeError):
    """A live call was refused by max_hold or max_spend; it was not sent."""


class BadReply(RuntimeError):
    """SIE answered, but not in the expected shape."""


@dataclass
class CreditBudget:
    """Credits charged in one run, shared by every SIE model in that run."""

    max_spend: int
    spent: int = 0
    live_calls: int = 0


def chat_body(model: str, messages: list[dict[str, str]],
              max_completion_tokens: int) -> dict[str, Any]:
    """The exact body chat_completions sends (build_chat_body keeps this order
    and leaves out unset fields), so the quote is for the request we send."""
    return {"model": model, "messages": messages,
            "max_completion_tokens": max_completion_tokens, "temperature": 0.0}


def cache_key(model: str, revision: str, body: dict[str, Any], version: str) -> str:
    material = {"model": model, "revision": revision, "body": body,
                "parser_version": version}
    text = json.dumps(material, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def reply_text(reply: Any) -> str:
    try:
        content = reply["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as error:
        raise BadReply(f"no choices[0].message.content ({type(error).__name__})")
    if not isinstance(content, str):
        raise BadReply("message content is not text")
    return content


def same_body_as_sdk(body: dict[str, Any]) -> None:
    """Refuse to send if the installed SDK would build a different body than
    the one we were quoted for."""
    try:
        from sie_sdk.client._shared import build_chat_body
    except ImportError:
        return  # no SDK: only reachable with a mock client
    built = build_chat_body(body["model"], body["messages"], stream=False,
                            max_completion_tokens=body["max_completion_tokens"],
                            temperature=body["temperature"])
    if built != body:
        raise BadReply(f"SDK would send {built!r}, quoted {body!r}")


class SieChat:
    """Every failure raises; callers turn that into a safe fallback."""

    def __init__(self, client: Any, model: str, revision: str, max_completion_tokens: int,
                 budget: CreditBudget, max_hold: int, version: str,
                 cache_dir: Path = CACHE_DIR, read_timeout_s: float = 30,
                 provision_timeout_s: float = 120) -> None:
        self.client = client
        self.model = model
        self.revision = revision
        self.max_completion_tokens = max_completion_tokens
        self.budget = budget
        self.max_hold = max_hold
        self.version = version
        self.cache_dir = cache_dir
        self.read_timeout_s = read_timeout_s
        self.provision_timeout_s = provision_timeout_s
        self.records: list[dict[str, Any]] = []

    def body(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        return chat_body(self.model, messages, self.max_completion_tokens)

    def quote(self, body: dict[str, Any]) -> int:
        credits = self.client.estimate(ENDPOINT, body)["estimated_credits"]
        if not isinstance(credits, int) or credits < 0:
            raise BadReply(f"estimate gave {credits!r}")
        return credits

    def complete(self, messages: list[dict[str, str]], **tags: Any) -> str:
        body = self.body(messages)
        path = self.cache_dir / f"{cache_key(self.model, self.revision, body, self.version)}.json"
        if path.exists():
            record = json.loads(path.read_text(encoding="utf-8"))
            self.records.append(record | {"from_cache": True})
            return record["content"]
        budget = self.budget
        if budget.spent >= budget.max_spend:
            raise CreditLimit(f"already charged {budget.spent} of {budget.max_spend} this run")
        quoted = self.quote(body)
        if quoted > self.max_hold:
            raise CreditLimit(f"quote {quoted} is above the hold limit {self.max_hold}")
        same_body_as_sdk(body)
        budget.live_calls += 1
        reply = self.client.chat_completions(
            self.model, body["messages"],
            max_completion_tokens=self.max_completion_tokens, temperature=0.0,
            read_timeout_s=self.read_timeout_s,
            provision_timeout_s=self.provision_timeout_s,
        )
        meta = reply.get("request", {}) if isinstance(reply, dict) else {}
        charged = meta.get("credits_debited", 0)  # absent means nothing charged
        budget.spent += charged if isinstance(charged, int) else quoted
        text = reply_text(reply)
        choice = reply["choices"][0]
        record = {
            "content": text, "model": self.model, "revision": self.revision, **tags,
            "served_model": reply.get("model"), "request_id": meta.get("id") or reply.get("id"),
            # "length" means the answer was cut off at max_completion_tokens
            "finish_reason": choice.get("finish_reason") if isinstance(choice, dict) else None,
            "usage": reply.get("usage"),  # the real token counts
            "quoted_credits": quoted, "credits_debited": charged,
            "credits_debited_decimal": meta.get("credits_debited_decimal"),
            "execution_revision": getattr(self.client, "last_model_revision", None),
            "parser_version": self.version,
        }
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as file:
                json.dump(record, file, indent=2)
        except FileExistsError:
            pass
        self.records.append(record | {"from_cache": False})
        return text
