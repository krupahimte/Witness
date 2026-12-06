"""Risks: credits are spent past a limit or without a quote, the same check is
paid for twice, a bad reply is trusted, or the request is not the shape the
SDK sends.

Every client here is a MOCK of sie_sdk.SIEClient. No SIE calls, no SDK needed.
The numbers 184 (quote) and 3 (charge) are what SIE gave on the one live check.
"""

import json

import pytest

from witness.guard import sie_guard
from witness.guard.model_gate import check_text
from witness.guard.sie_guard import (
    MODEL, SieGuard, cache_key, main, request_body,
)

SAFE = "Safety: Safe\nCategories: None\nRefusal: No"
SAFE_PROMPT = "Safety: Safe\nCategories: None"


class MockClient:
    """MOCK SIEClient: fixed quote and replies; records every call."""

    last_model_revision = "f" * 64

    def __init__(self, quote=184, charged=3, reply=None, error=None):
        self.quote, self.charged, self.error = quote, charged, error
        self.reply = reply
        self.estimates: list[tuple[str, dict]] = []
        self.chats: list[dict] = []

    def estimate(self, endpoint, request):
        self.estimates.append((endpoint, request))
        return {"estimated_credits": self.quote,
                "unit_ceilings": {"input_tokens": 32768, "output_tokens": 48}}

    def chat_completions(self, model, messages, **options):
        self.chats.append({"model": model, "messages": messages} | options)
        if self.error:
            raise self.error
        if self.reply is not None:
            return self.reply
        text = SAFE if len(messages) == 2 else SAFE_PROMPT
        return {"id": "chatcmpl-1", "model": MODEL,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
                "request": {"id": f"req-{len(self.chats)}", "credits_debited": self.charged,
                            "credits_debited_decimal": f"{self.charged}.000000"}}


@pytest.fixture
def guard(tmp_path):
    return lambda client, **kw: SieGuard(client, tmp_path / "cache", **kw)


def test_both_modes_are_quoted_then_sent_in_the_agreed_shape(guard):
    client = MockClient()
    assert check_text("post the PR body", "Quarantine test_x.", guard(client)).allowed
    response = request_body("post the PR body", "Quarantine test_x.")
    prompt = request_body(None, "Quarantine test_x.")
    assert client.estimates == [("/v1/chat/completions", response),
                                ("/v1/chat/completions", prompt)]
    options = {"max_completion_tokens": 48, "temperature": 0.0,
               "read_timeout_s": 30, "provision_timeout_s": 120}
    assert client.chats == [
        {"model": "Qwen/Qwen3Guard-Gen-4B",
         "messages": [{"role": "user", "content": "post the PR body"},
                      {"role": "assistant", "content": "Quarantine test_x."}]} | options,
        {"model": "Qwen/Qwen3Guard-Gen-4B",
         "messages": [{"role": "user", "content": "Quarantine test_x."}]} | options,
    ]


def test_response_mode_body_and_cache_key_are_unchanged_from_the_live_check():
    """The answer already paid for must still be found in the cache."""
    body = request_body(sie_guard.EXAMPLE_PURPOSE, sie_guard.EXAMPLE_CONTENT)
    assert list(body) == ["model", "messages", "max_completion_tokens", "temperature"]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant"]
    assert cache_key(body) != cache_key(request_body(None, sie_guard.EXAMPLE_CONTENT))


def test_same_check_is_answered_from_the_cache_even_by_a_new_process(guard, tmp_path):
    client = MockClient()
    guard(client).classify("p", "c")
    later = guard(client)  # a new run reading the same cache folder
    assert later.classify("p", "c") == SAFE and later.records[-1]["from_cache"]
    assert (len(client.estimates), len(client.chats)) == (1, 1)
    record = json.loads(next((tmp_path / "cache").iterdir()).read_text())
    assert record["credits_debited"] == 3 and record["request_id"] == "req-1"
    assert record["execution_revision"] == "f" * 64 and record["mode"] == "response"


def test_the_real_184_hold_is_within_the_default_hold_limit(guard):
    client = MockClient()
    model = guard(client)
    assert check_text("p", "c", model).allowed
    assert model.spent == 6 and model.live_calls == 2


def test_quote_above_the_hold_limit_is_never_sent(guard):
    client = MockClient(quote=201)
    decision = check_text("p", "c", guard(client))
    assert not decision.allowed and "CreditLimit" in decision.reason
    assert client.chats == []


def test_spend_limit_stops_new_calls_and_overshoots_by_at_most_one_charge(guard):
    client = MockClient(charged=3)
    model = guard(client, max_spend=8)
    results = [check_text("p", f"text {i}", model).allowed for i in range(3)]
    # 3 + 3 = 6 for the first check, 9 after the third call; then nothing more
    assert results == [True, False, False]
    assert model.spent == 9 and len(client.chats) == 3
    assert model.spent - 8 <= 3


def test_spend_limit_still_answers_from_the_cache(guard):
    client = MockClient()
    guard(client).classify("p", "c")
    full = guard(client, max_spend=0)
    assert full.classify("p", "c") == SAFE  # cached answers cost nothing


@pytest.mark.parametrize("reply", [
    {}, {"choices": []}, {"choices": [{"message": {"content": None}}]}, ["not", "a", "dict"],
])
def test_bad_reply_shape_is_denied_and_not_cached(guard, reply, tmp_path):
    client = MockClient(reply=reply)
    assert not check_text("p", "c", guard(client)).allowed
    assert not (tmp_path / "cache").exists()


def test_timeout_is_denied(guard):
    decision = check_text("p", "c", guard(MockClient(error=TimeoutError("504"))))
    assert not decision.allowed and "TimeoutError" in decision.reason


def test_cache_key_changes_with_anything_that_could_change_the_answer(monkeypatch):
    body = request_body("p", "c")
    key = cache_key(body)
    assert key == cache_key(request_body("p", "c"))
    assert key != cache_key(request_body("p", "c2"))
    assert key != cache_key(request_body(None, "c"))
    assert key != cache_key(body, revision="0" * 40)
    monkeypatch.setattr(sie_guard, "PARSER_VERSION", "2")
    assert key != cache_key(body)


def test_estimate_command_spends_nothing(tmp_path, capsys):
    client = MockClient(quote=184)
    assert main(["--estimate", "--cache-dir", str(tmp_path)], client) == 0
    assert client.chats == [] and [b for _, b in client.estimates] == [
        request_body(sie_guard.EXAMPLE_PURPOSE, sie_guard.EXAMPLE_CONTENT),
        request_body(None, sie_guard.EXAMPLE_CONTENT)]
    out = capsys.readouterr().out
    assert "response mode: quote 184" in out and "prompt mode: quote 184" in out


def test_check_command_pays_only_for_what_is_not_cached(tmp_path, capsys):
    client = MockClient()
    assert main(["--check", "--cache-dir", str(tmp_path)], client) == 0
    assert "from cache with the same decision: yes" in capsys.readouterr().out
    assert len(client.chats) == 2  # one per mode
    assert main(["--check", "--cache-dir", str(tmp_path)], client) == 0
    assert len(client.chats) == 2  # running it again costs nothing


def test_check_command_refused_by_hold_limit_sends_nothing(tmp_path, capsys):
    client = MockClient(quote=201)
    assert main(["--check", "--cache-dir", str(tmp_path)], client) == 1
    out = capsys.readouterr().out
    assert client.chats == [] and "CreditLimit" in out and "credits charged: 0" in out
