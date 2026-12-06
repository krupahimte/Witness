import json
from types import SimpleNamespace

import pytest

from eval.sie_budget import BudgetExceeded, TrialBudget


def client_and_request(quote, endpoint="/v1/chat/completions"):
    seen = []
    def estimate(endpoint, payload, timeout):
        seen.append((endpoint, payload))
        return {"estimated_credits": quote}
    sdk = SimpleNamespace(_client=SimpleNamespace(event_hooks={}), estimate=estimate)
    payload = {"model": "TOY-chat", "messages": [{"role": "user", "content": "TOY"}],
               "max_completion_tokens": 8, "temperature": 0.0}
    request = SimpleNamespace(method="POST", url=SimpleNamespace(path=endpoint), extensions={},
        headers={"content-type": "application/json"}, read=lambda: json.dumps(payload).encode())
    return sdk, request, seen, payload


def test_chat_uses_exact_payload_preflight_and_same_persistent_ceiling(tmp_path):
    budget = TrialBudget(tmp_path/"ledger.json")
    sdk, request, seen, payload = client_and_request(2)
    budget.attach(sdk)
    sdk._client.event_hooks["request"][0](request)
    assert seen == [("/v1/chat/completions", payload)]
    assert budget.reserved == 2
    assert request.extensions["witness_trial_ordinal"] == 1


@pytest.mark.parametrize("hold", [184, 299])
def test_large_chat_hold_is_refused_without_weakening_credit_limit(tmp_path, hold):
    budget = TrialBudget(tmp_path/"ledger.json")
    sdk, request, seen, _ = client_and_request(hold)
    budget.attach(sdk)
    with pytest.raises(BudgetExceeded, match="ceiling"):
        sdk._client.event_hooks["request"][0](request)
    assert len(seen) == 1
    assert budget.reserved == 0
    assert not budget.data["reservations"]


def test_chat_cache_only_and_similar_endpoint_are_not_dispatched(tmp_path):
    for cache_only, endpoint in ((True, "/v1/chat/completions"), (False, "/v1/chat/completions-extra")):
        budget = TrialBudget(tmp_path/("cached.json" if cache_only else "wrong.json"))
        sdk, request, seen, _ = client_and_request(2, endpoint)
        budget.attach(sdk, cache_only=cache_only)
        with pytest.raises(BudgetExceeded):
            sdk._client.event_hooks["request"][0](request)
        assert not seen
        assert not budget.data["reservations"]
