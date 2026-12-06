"""BudgetedBackend: credit cap and attempt ledger, with MOCK backends only."""

import copy

import pytest
from sie_mocks import PII_MODEL, RESPONSE, TEXTS, CountingBackend, MockSDKClient

from witness.sie.backend import ModelCall, ModelUnavailable
from witness.sie.budget import BudgetedBackend
from witness.sie.cache import CachedBackend
from witness.sie.client import SIEBackend


class PricedBackend(CountingBackend):
    """MOCK: like CountingBackend, but each call charges `price` (None = unreported)."""

    def __init__(self, price):
        super().__init__()
        self.price = price

    def _call(self, model, task, items):
        self.calls += 1
        return ModelCall(model=model, revision=self.rev, task=task, items=items,
                         cached=False, credits=self.price, request_id=f"MOCK-{self.calls}")


def test_bad_caps_are_refused():
    with pytest.raises(ValueError):
        BudgetedBackend(CountingBackend(), 0, 1)
    with pytest.raises(ValueError):
        BudgetedBackend(CountingBackend(), 5, 0)


def test_cap_reached_refuses_the_next_call_without_calling():
    inner = CountingBackend()  # MOCK: 2 credits per call
    budget = BudgetedBackend(inner, max_credits=5, max_credits_per_request=2)
    budget.classify("MOCK-model", ["a"], ["x"])
    budget.classify("MOCK-model", ["a"], ["x"])
    with pytest.raises(ModelUnavailable, match="credit cap"):
        budget.classify("MOCK-model", ["a"], ["x"])  # 4 + up to 2 > 5
    assert inner.calls == 2 and budget.credits_used == 4.0
    assert [e["refused"] for e in budget.ledger] == [False, False, True]
    assert [e["request_id"] for e in budget.ledger] == ["MOCK-1", "MOCK-2", None]
    assert budget.ledger[-1]["credits_used_after"] == 4.0


def test_decide_counts_one_request_per_text():
    inner = CountingBackend()
    budget = BudgetedBackend(inner, max_credits=5, max_credits_per_request=2)
    with pytest.raises(ModelUnavailable, match="up to 6"):
        budget.decide("MOCK-model", ["a", "b", "c"], ["x", "y"])
    assert inner.calls == 0 and budget.ledger[0]["requests"] == 3


def test_unknown_charge_stops_all_later_calls():
    inner = PricedBackend(price=None)  # MOCK: credits not reported
    budget = BudgetedBackend(inner, max_credits=100, max_credits_per_request=1)
    budget.embed("MOCK-model", ["a"])
    assert budget.credits_unknown and budget.ledger[0]["credits_used_after"] is None
    with pytest.raises(ModelUnavailable, match="unknown"):
        budget.embed("MOCK-model", ["a"])
    assert inner.calls == 1


def test_charge_above_the_ceiling_is_flagged():
    budget = BudgetedBackend(PricedBackend(price=3.0), max_credits=10,
                             max_credits_per_request=1)
    budget.classify("MOCK-model", ["a"], ["x"])
    assert budget.ledger[0]["over_ceiling"] is True and budget.credits_used == 3.0


def test_failed_validation_is_in_the_ledger_with_its_charge():
    bad = copy.deepcopy(RESPONSE)
    bad[1]["entities"][0]["score"] = 1.5  # MOCK corruption of a RECORDED response
    budget = BudgetedBackend(SIEBackend(client=MockSDKClient(extract=bad)),
                             max_credits=10, max_credits_per_request=2)
    with pytest.raises(ModelUnavailable, match="invalid model response"):
        budget.extract(PII_MODEL, TEXTS)
    [entry] = budget.ledger
    assert entry["refused"] is False and "invalid model response" in entry["error"]
    assert entry["request_id"] == RESPONSE[0]["request"]["id"]
    assert entry["credits"] == 2.0 and budget.credits_used == 2.0


def test_sdk_error_without_a_charge_makes_spend_unknown():
    budget = BudgetedBackend(SIEBackend(client=MockSDKClient(error=TimeoutError())),
                             max_credits=10, max_credits_per_request=2)
    with pytest.raises(ModelUnavailable):
        budget.extract(PII_MODEL, TEXTS)
    assert budget.ledger[0]["credits"] is None and budget.credits_unknown


def test_cache_hit_is_in_the_ledger_and_spends_nothing(tmp_path):
    inner = CountingBackend()
    budget = BudgetedBackend(CachedBackend(inner, tmp_path), max_credits=10,
                             max_credits_per_request=2)
    budget.extract("MOCK-model", ["a"])
    budget.extract("MOCK-model", ["a"])
    assert inner.calls == 1 and budget.credits_used == 2.0
    assert [e["cached"] for e in budget.ledger] == [False, True]
    assert budget.ledger[1]["credits"] is None
    assert budget.ledger[1]["request_id"] == "MOCK-1"
