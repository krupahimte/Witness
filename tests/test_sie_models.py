"""Risks: the live model check spends more than it was allowed, runs without a
spend limit, pays twice for the same answer, or calls an unusable answer usable.

Every client here is a MOCK of sie_sdk.SIEClient; no SIE calls. The quote of
299 is what SIE gave for Qwen/Qwen3.5-4B on 2026-12-06.
"""

import json

import pytest

from test_sie_guard import MockClient
from witness import sie_models

ORDER = json.dumps({"order": ["shuffled_order", "repeat", "isolation", "xdist", "environment"]})
TEXT = "The test sometimes failed the same way and passed in the other runs."


class ChatClient(MockClient):
    """MOCK SIE chat model: answers the order prompt and the explain prompt."""

    def __init__(self, order=ORDER, text=TEXT, finish="stop", **kw):
        super().__init__(**kw)
        self.order, self.text, self.finish = order, text, finish

    def chat_completions(self, model, messages, **options):
        self.chats.append({"model": model, "messages": messages} | options)
        content = self.order if '"order"' in messages[0]["content"] else self.text
        return {"id": "c", "model": model,
                "choices": [{"message": {"content": content}, "finish_reason": self.finish}],
                "usage": {"prompt_tokens": 210, "completion_tokens": 40},
                "request": {"id": f"req-{len(self.chats)}", "credits_debited": self.charged}}


def check(tmp_path, client, *extra):
    return sie_models.main(["--check", "Qwen/Qwen3.5-4B", "--cache-dir", str(tmp_path),
                            *extra], client)


def test_check_refuses_to_start_without_a_spend_limit(tmp_path):
    client = ChatClient()
    with pytest.raises(SystemExit):
        check(tmp_path, client)
    assert client.estimates == [] and client.chats == []


def test_check_sends_each_prompt_once_then_replays_from_the_cache(tmp_path, capsys):
    client = ChatClient(quote=299, charged=12)
    assert check(tmp_path, client, "--max-hold", "300", "--max-spend", "120") == 0
    out = capsys.readouterr().out
    assert len(client.chats) == 2 and out.count("USABLE:") == 2
    assert "same answers: yes" in out and "live calls: 2, credits charged: 24" in out
    assert '"completion_tokens": 40' in out and "finish_reason 'stop'" in out
    assert check(tmp_path, client, "--max-hold", "300", "--max-spend", "120") == 0
    assert len(client.chats) == 2  # a second run costs nothing


def test_a_cache_that_does_not_work_is_reported(tmp_path, capsys, monkeypatch):
    class NoCache(sie_models.SieChat):
        def complete(self, messages, **tags):
            for old in self.cache_dir.glob("*.json"):
                old.unlink()  # forget every answer, so each call is live again
            return super().complete(messages, **tags)

    monkeypatch.setattr(sie_models, "SieChat", NoCache)
    client = ChatClient(quote=299, charged=12)
    assert check(tmp_path, client, "--max-hold", "300", "--max-spend", "120") == 1
    assert len(client.chats) == 4 and "same answers: NO" in capsys.readouterr().out


def test_the_real_299_hold_is_refused_by_the_default_hold_limit(tmp_path, capsys):
    client = ChatClient(quote=299)
    assert check(tmp_path, client, "--max-spend", "120") == 1
    assert client.chats == [] and "above the hold limit 200" in capsys.readouterr().out


def test_spend_limit_stops_the_second_call(tmp_path, capsys):
    client = ChatClient(quote=299, charged=12)
    assert check(tmp_path, client, "--max-hold", "300", "--max-spend", "10") == 1
    assert len(client.chats) == 1 and "already charged 12 of 10" in capsys.readouterr().out


@pytest.mark.parametrize("order,text,expected", [
    ("<think>" + "x" * 900, TEXT, "plan_order"),           # reasoning ran out of tokens
    (ORDER, "This is a regression.", "explain"),             # contradicts the verdict
    (ORDER, "It failed twice in six runs.", "explain"),      # D69: counts come from code
])
def test_an_answer_triage_would_not_use_is_reported_as_not_usable(
        tmp_path, capsys, order, text, expected):
    client = ChatClient(order=order, text=text, finish="length", quote=299)
    check(tmp_path, client, "--max-hold", "300", "--max-spend", "120")
    out = capsys.readouterr().out
    assert out.count("NOT USABLE") == 1 and "finish_reason 'length'" in out
    block = out.split(f"{expected}: raw")[1].split("\n")[1]
    assert "NOT USABLE" in block


def test_estimate_body_is_still_the_one_quoted_on_2026_12_06():
    """Same output cap (320) as the quotes the user already ran."""
    client = MockClient(quote=299)
    sie_models.main(["--estimate", "Qwen/Qwen3.5-4B"], client)
    assert {b["max_completion_tokens"] for _, b in client.estimates} == {320}
