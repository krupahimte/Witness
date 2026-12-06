"""SIEBackend response checks, using a MOCK SDK client (no network, no sie_sdk)."""

import copy

import pytest
from sie_mocks import PII_MODEL, RESPONSE, TEXTS, MockSDKClient

from witness.sie.backend import ModelUnavailable
from witness.sie.client import SIEBackend


def backend(**kwargs):
    client = MockSDKClient(**kwargs)
    return SIEBackend(client=client), client


def corrupted(change):
    """A MOCK response: the RECORDED one with one deliberate corruption."""
    data = copy.deepcopy(RESPONSE)
    change(data)
    return data


def test_valid_response_is_accepted_and_costed_once_per_request():
    sie, client = backend()
    results, call = sie.extract(PII_MODEL, TEXTS)
    assert [len(r.entities) for r in results] == [0, 3]
    assert results[1].entities[0]["label"] == "email address"
    # Request metadata repeats on each item: 2 credits for the request, not 4.
    assert call.credits == 2.0
    assert call.request_id == RESPONSE[0]["request"]["id"]
    assert call.revision == "MOCK-rev-1" and call.cached is False and call.items == 2
    assert call.latency_s is not None and call.latency_s >= 0
    assert sie.last_execution_revision == "MOCK-execution-revision"
    _, args, kwargs = client.calls[-1]
    assert args[1] == [{"id": "0", "text": TEXTS[0]}, {"id": "1", "text": TEXTS[1]}]
    assert kwargs["provision_timeout_s"] == 120.0 and kwargs["max_oom_retries"] == 1


@pytest.mark.parametrize("change", [
    pytest.param(lambda d: d[1]["entities"][0].update(start=18), id="shifted-start"),
    pytest.param(lambda d: d[1]["entities"][0].update(text="john@example.com"), id="wrong-text"),
    pytest.param(lambda d: d[1]["entities"][1].update(end=999), id="end-past-text"),
    pytest.param(lambda d: d[1]["entities"][1].update(start=None), id="no-offsets"),
    pytest.param(lambda d: d[1]["entities"][2].update(score=1.5), id="score-above-1"),
    pytest.param(lambda d: d[1]["entities"][2].update(score="high"), id="score-not-number"),
    pytest.param(lambda d: d[1]["entities"][2].update(label=""), id="no-type"),
    pytest.param(lambda d: d.pop(), id="too-few-items"),
    pytest.param(lambda d: d.reverse(), id="items-out-of-order"),
    pytest.param(lambda d: d[0].update(error={"code": "X", "message": "m"}), id="item-error"),
    pytest.param(lambda d: d[1]["request"].update(id="other"), id="two-requests"),
])
def test_corrupted_mock_response_is_rejected(change):
    sie, _ = backend(extract=corrupted(change))
    with pytest.raises(ModelUnavailable, match="invalid model response"):
        sie.extract(PII_MODEL, TEXTS)


def test_unrequested_entity_type_is_rejected_and_types_reach_the_sdk():
    sie, client = backend()
    with pytest.raises(ModelUnavailable):
        sie.extract(PII_MODEL, TEXTS, entity_types=["email address"])
    assert client.calls[-1][2]["label" + "s"] == ["email address"]


def test_sdk_errors_become_unavailable_without_the_input_text():
    sie, _ = backend(error=TimeoutError(f"read timed out on {TEXTS[1]}"))
    with pytest.raises(ModelUnavailable) as caught:
        sie.extract(PII_MODEL, TEXTS)
    assert str(caught.value) == "SIE call failed: TimeoutError"


def test_missing_key_or_sdk_is_unavailable(monkeypatch):
    monkeypatch.delenv("SIE_API_KEY", raising=False)
    with pytest.raises(ModelUnavailable):
        SIEBackend().extract(PII_MODEL, TEXTS)


def test_classify_accepts_requested_classes_only():
    ok = [{"id": "0", "classifications": [{"label": "infra", "score": 0.2},  # MOCK
                                         {"label": "product", "score": 0.7}]}]
    sie, _ = backend(extract=ok)
    rows, call = sie.classify("MOCK/classifier", ["x"], ["product", "infra"])
    assert rows[0].scores == [("product", 0.7), ("infra", 0.2)] and call.task == "classify"
    bad = [{"id": "0", "classifications": [{"label": "other", "score": 0.2}]}]  # MOCK
    sie, _ = backend(extract=bad)
    with pytest.raises(ModelUnavailable):
        sie.classify("MOCK/classifier", ["x"], ["product", "infra"])


def test_embed_checks_count_and_dimensions():
    sie, _ = backend(encode=[{"dense": [0.1, 0.2, 0.3]}, {"dense": [0.0, 1.0, 0.5]}])  # MOCK
    vectors, call = sie.embed("MOCK/embedder", ["a", "b"])
    assert vectors == [[0.1, 0.2, 0.3], [0.0, 1.0, 0.5]] and call.credits is None
    for encode in ([{"dense": [0.1, 0.2]}, {"dense": [0.1, 0.2]}],       # MOCK: not catalogue dims
                   [{"dense": [0.1, 0.2, 0.3]}],                        # MOCK: one missing
                   [{"dense": [0.1, 0.2, 0.3]}, {"dense": [0.1, float("nan"), 0.3]}]):
        sie, _ = backend(encode=encode)
        with pytest.raises(ModelUnavailable):
            sie.embed("MOCK/embedder", ["a", "b"])


def test_rerank_returns_scores_in_input_order():
    scores = {"scores": [{"item_id": "1", "score": 0.9, "rank": 0},   # MOCK
                         {"item_id": "0", "score": 0.1, "rank": 1}]}
    sie, client = backend(score=scores)
    values, _ = sie.rerank("MOCK/reranker", "q", ["d0", "d1"])
    assert values == [0.1, 0.9]
    assert client.calls[-1][1][1] == {"text": "q"}
    sie, _ = backend(score={"scores": [{"item_id": "1", "score": 0.9, "rank": 0}] * 2})  # MOCK
    with pytest.raises(ModelUnavailable):
        sie.rerank("MOCK/reranker", "q", ["d0", "d1"])


def test_decide_without_sdk_is_unavailable(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "sie_sdk", None)
    monkeypatch.setitem(sys.modules, "sie_sdk.systemone", None)
    sie, _ = backend()
    with pytest.raises(ModelUnavailable):
        sie.decide("MOCK/decider", ["x"], ["a", "b"])
