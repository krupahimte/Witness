"""No inference may escape an unknown, over-budget or expired quote."""

import json
from types import SimpleNamespace

import pytest

from eval.sie_budget import BudgetExceeded, TrialBudget, read_key_file


def test_reserve_settle_restart_and_unknown_charge_are_conservative(tmp_path):
    path = tmp_path/"ledger.json"
    budget = TrialBudget(path, 20., 3)
    assert budget.reserve("/v1/extract/model", b"TOY", {"estimated_credits": 12}) == 1
    with pytest.raises(BudgetExceeded):
        budget.reserve("/v1/extract/model", b"TOY", {"estimated_credits": 10})
    budget.settle(1, 1, "TOY-request")
    budget.reserve("/v1/extract/model", b"TOY", {"estimated_credits": 15})
    assert budget.reserved == 16  # unknown second charge retains its full quote
    restored = TrialBudget(path, 20., 3)
    assert restored.reserved == 16
    with pytest.raises(BudgetExceeded):
        restored.settle(2, 16)  # cannot silently accept a charge above its quote
    with pytest.raises(ValueError):
        TrialBudget(path, 100., 3)  # no budget reset midway


def test_exact_request_is_quoted_before_dispatch_and_payload_never_saved(tmp_path):
    budget = TrialBudget(tmp_path/"ledger.json", 20., 1)
    quotes = []
    sdk = SimpleNamespace(_client=SimpleNamespace(event_hooks={}))
    def estimate(endpoint, payload, timeout):
        quotes.append((endpoint, payload, timeout))
        return {"estimated_credits": 2}
    sdk.estimate = estimate
    budget.attach(sdk)
    request = SimpleNamespace(method="POST", url=SimpleNamespace(path="/v1/extract/model"),
        headers={"content-type": "application/json"}, extensions={},
        read=lambda: b'{"items":[{"text":"TOY_PRIVATE_TEXT"}]}')
    sdk._client.event_hooks["request"][0](request)
    assert quotes[0][1]["items"][0]["text"] == "TOY_PRIVATE_TEXT"
    assert request.extensions["witness_trial_ordinal"] == 1
    assert "TOY_PRIVATE_TEXT" not in budget.path.read_text()
    with pytest.raises(BudgetExceeded):
        sdk._client.event_hooks["request"][0](request)


def test_failed_estimate_never_reserves_or_dispatches(tmp_path):
    budget = TrialBudget(tmp_path/"ledger.json", 20., 5)
    sdk = SimpleNamespace(_client=SimpleNamespace(event_hooks={}))
    sdk.estimate = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("TOY secret response"))
    budget.attach(sdk)
    req = SimpleNamespace(method="POST", url=SimpleNamespace(path="/v1/extract/model"),
        headers={}, extensions={}, read=lambda: b'{}')
    with pytest.raises(BudgetExceeded, match="no dispatch"):
        sdk._client.event_hooks["request"][0](req)
    assert budget.reserved == 0
    assert "TOY secret response" not in budget.path.read_text()


def test_key_reader_never_echoes_malformed_value(tmp_path):
    file = tmp_path/"private.env"
    file.write_text("SIE_API_KEY=TOY_SECRET\n")
    assert read_key_file(file) == "TOY_SECRET"
    file.write_text("SIE_API_KEY=TOY_SECRET\nSIE_API_KEY=other\n")
    with pytest.raises(ValueError) as error:
        read_key_file(file)
    assert "TOY_SECRET" not in str(error.value)
