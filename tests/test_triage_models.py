"""Tests for witness.triage_models. Every backend here is MOCK: scores are
invented to exercise the code paths and say nothing about model accuracy."""

import dataclasses
from datetime import UTC, datetime
from typing import get_args

import pytest

from witness.schemas import Axis, FailureRecord, StackFrame
from witness.sie.backend import Classified, ModelCall, ModelUnavailable, NullBackend
from witness.triage_models import (
    CATEGORIES,
    CATEGORY_TO_ORDER,
    CLASSIFY_TEXT_MAX_CHARS,
    DECIDE_TEXT_MAX_CHARS,
    DEFAULT_ORDER,
    METHOD_VERSION,
    ROUTES,
    TriageGuess,
    build_input,
    guess,
)

MODELS = {"classify": "MOCK/classify", "decide": "MOCK/decide"}
PHRASE = CATEGORIES  # category name -> text sent to the model


BASE = {
    "failure_id": "MOCK-1", "repo": "mock-owner/mock-repo", "commit": "aaaa01",
    "failed_at": datetime(2026, 12, 1, 10, tzinfo=UTC),
    "test_id": "tests/test_cache.py::test_expiry",
    "error_signature": "AssertionError: expected 3 got 2 at 0xdeadBEEF",
    "error_type": "AssertionError",
    "stack_frames": [StackFrame(file="src/cache.py", symbol="Cache.evict", line=88)],
    "log_redacted": "[MOCK] SECRET-LOG-LINE token=abc", "infra_signal": False,
}


def record(**changes) -> FailureRecord:
    return FailureRecord(**(BASE | changes))


class MockBackend:
    """MOCK backend: canned scores per task, or an exception per task."""

    def __init__(self, classify=None, decide=None):
        self.answers = {"classify": classify, "decide": decide}
        self.seen: list[tuple[str, str, list[str], list[str]]] = []

    def _answer(self, task, model, texts, options):
        self.seen.append((task, model, list(texts), list(options)))
        answer = self.answers[task]
        if answer is None:
            raise ModelUnavailable(f"MOCK {task} unavailable")
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer[0], Classified):
            rows = answer  # already a full (possibly malformed) result list
        else:
            rows = [Classified(list(answer))]
        call = ModelCall(model=model, revision="MOCK-rev", task=task, items=len(texts),
                         cached=False, latency_s=0.1, credits=1.0, request_id=f"MOCK-{task}")
        return rows, call

    def classify(self, model, texts, classes):
        return self._answer("classify", model, texts, classes)

    def decide(self, model, texts, choices):
        return self._answer("decide", model, texts, choices)


def cls(name, score):
    return (PHRASE[name], score)


def test_every_order_is_a_permutation_of_the_five_axes():
    every_axis = sorted(get_args(Axis))
    assert sorted(DEFAULT_ORDER) == every_axis
    assert set(CATEGORY_TO_ORDER) == set(CATEGORIES)
    for order in CATEGORY_TO_ORDER.values():
        if order is not None:
            assert sorted(order) == every_axis and len(order) == 5


def test_likely_trigger_comes_first():
    assert CATEGORY_TO_ORDER["order_dependent"][0] == "shuffled_order"
    assert CATEGORY_TO_ORDER["shared_state_pollution"][0] == "isolation"
    assert CATEGORY_TO_ORDER["concurrency"][0] == "xdist"
    assert CATEGORY_TO_ORDER["time_or_timezone"][0] == "environment"
    assert CATEGORY_TO_ORDER["environment_or_locale"][0] == "environment"
    for name in ("unknown", "product_regression", "infra", "network_or_external"):
        assert CATEGORY_TO_ORDER[name] is None


def test_mock_classify_gives_category_and_order():
    backend = MockBackend(classify=[cls("order_dependent", 0.8), cls("unknown", 0.1)],
                          decide=[("needs_reruns", 0.7), ("infra", 0.2),
                                  ("existing_quarantine", 0.1)])
    result = guess(record(), backend, MODELS)
    assert (result.category_guess, result.category_conf) == ("order_dependent", 0.8)
    assert result.axis_order == list(CATEGORY_TO_ORDER["order_dependent"])
    assert (result.decide, result.decide_conf) == ("needs_reruns", 0.7)
    assert result.error is None and result.method == METHOD_VERSION
    # The model is asked over the full fixed sets, with the slot's model ID.
    assert backend.seen[0][1] == "MOCK/classify"
    assert backend.seen[0][3] == list(CATEGORIES.values())
    assert backend.seen[1][1] == "MOCK/decide" and backend.seen[1][3] == list(ROUTES)


def test_low_confidence_gives_no_order_but_keeps_the_guess():
    backend = MockBackend(classify=[cls("concurrency", 0.3)], decide=None)
    result = guess(record(), backend, MODELS)
    assert result.category_guess == "concurrency" and result.axis_order is None
    raised = guess(record(), backend, MODELS, min_category_conf=0.2)
    assert raised.axis_order == list(CATEGORY_TO_ORDER["concurrency"])
    with pytest.raises(ValueError):
        guess(record(), backend, MODELS, min_category_conf=1.5)


def test_category_without_trigger_uses_rules_order():
    backend = MockBackend(classify=[cls("product_regression", 0.99)], decide=None)
    assert guess(record(), backend, MODELS).axis_order is None


def test_unknown_class_name_is_dropped():
    backend = MockBackend(classify=[("flake", 0.99), ("order_dependent", 0.9),
                                    cls("randomness", 0.6)], decide=None)
    result = guess(record(), backend, MODELS)
    # "order_dependent" is the stored name, not the phrase sent, so it is dropped too.
    assert result.category_guess == "randomness" and result.category_conf == 0.6
    assert any("name not requested" in note for note in result.notes)


def test_confidence_out_of_range_is_dropped():
    backend = MockBackend(
        classify=[cls("concurrency", 1.7), cls("infra", -0.1), cls("randomness", float("nan")),
                  cls("unknown", True), cls("timing_or_async", 0.55)],
        decide=[("infra", 2.0), ("needs_reruns", 0.4)])
    result = guess(record(), backend, MODELS)
    assert result.category_guess == "timing_or_async" and result.category_conf == 0.55
    assert result.decide == "needs_reruns" and result.decide_conf == 0.4


def test_nothing_valid_leaves_the_stage_empty_with_an_error():
    backend = MockBackend(classify=[("not-a-class", 0.9)], decide=[("infra", 9.0)])
    result = guess(record(), backend, MODELS)
    assert result.category_guess is None and result.category_conf is None
    assert result.axis_order is None and result.decide is None
    assert "classify: no valid category score" in result.error
    assert "decide: no valid route score" in result.error
    assert len(result.calls) == 2  # the calls were still made and are recorded


def test_malformed_output_is_an_error_not_a_crash():
    backend = MockBackend(classify=[Classified([cls("concurrency", 0.9)])] * 2,
                          decide=[Classified([("needs_reruns", 0.9)])])
    result = guess(record(), backend, MODELS)
    assert result.category_guess is None and "expected exactly one result" in result.error
    assert result.decide == "needs_reruns"


def test_classify_unavailable_decide_still_works():
    backend = MockBackend(classify=None, decide=[("infra", 0.9), ("needs_reruns", 0.1)])
    result = guess(record(), backend, MODELS)
    assert result.category_guess is None and result.axis_order is None
    assert (result.decide, result.decide_conf) == ("infra", 0.9)
    assert result.error.startswith("classify:") and "decide" not in result.error
    assert [c.task for c in result.calls] == ["decide"]


def test_decide_unavailable_classify_still_works():
    backend = MockBackend(classify=[cls("time_or_timezone", 0.9)], decide=None)
    result = guess(record(), backend, MODELS)
    assert result.axis_order == list(CATEGORY_TO_ORDER["time_or_timezone"])
    assert result.decide is None and result.decide_conf is None
    assert result.error.startswith("decide:")


def test_missing_model_slot_is_unavailable():
    backend = MockBackend(classify=[cls("concurrency", 0.9)], decide=[("infra", 0.9)])
    result = guess(record(), backend, {"decide": "MOCK/decide"})
    assert result.category_guess is None and result.decide == "infra"
    assert "no model configured for 'classify'" in result.error


def test_null_backend_gives_all_none_with_errors():
    result = guess(record(), NullBackend(), MODELS)
    assert result == TriageGuess(error=result.error, notes=[])
    assert "classify:" in result.error and "decide:" in result.error
    assert result.calls == []


def test_infra_route_is_only_a_suggestion():
    backend = MockBackend(classify=[cls("infra", 0.99)], decide=[("infra", 0.99)])
    result = guess(record(), backend, MODELS)
    assert result.decide == "infra" and result.category_guess == "infra"
    names = {f.name for f in dataclasses.fields(TriageGuess)}
    assert "infra_signal" not in names and "verdict" not in names
    assert "infra_signal" not in repr(result)
    assert result.axis_order is None  # an infra category changes nothing about reruns


def test_existing_quarantine_needs_evidence():
    scores = [("existing_quarantine", 0.8), ("needs_reruns", 0.15), ("infra", 0.05)]
    without = guess(record(), MockBackend(decide=scores), MODELS)
    assert (without.decide, without.decide_conf) == ("needs_reruns", None)
    assert any("no quarantine evidence" in note for note in without.notes)
    with_evidence = guess(record(), MockBackend(decide=scores), MODELS, existing_quarantine=True)
    assert (with_evidence.decide, with_evidence.decide_conf) == ("existing_quarantine", 0.8)


def test_same_input_same_output():
    def run():
        backend = MockBackend(classify=[cls("randomness", 0.6), cls("concurrency", 0.6)],
                              decide=[("needs_reruns", 0.5), ("infra", 0.5)])
        return guess(record(), backend, MODELS), backend.seen
    first, second = run(), run()
    assert first == second
    assert first[0].category_guess == "concurrency"  # ties broken by name
    assert first[0].decide == "infra"


def test_model_calls_are_recorded():
    backend = MockBackend(classify=[cls("concurrency", 0.9)], decide=[("needs_reruns", 0.9)])
    result = guess(record(), backend, MODELS)
    assert [(c.task, c.model, c.items) for c in result.calls] == [
        ("classify", "MOCK/classify", 1), ("decide", "MOCK/decide", 1)]


def test_input_is_sanitized_and_bounded():
    long_frames = [StackFrame(file=f"src/m{i}.py", symbol=f"f{i}", line=i + 1) for i in range(10)]
    rec = record(error_signature="E " * 500, stack_frames=long_frames)
    for limit in (CLASSIFY_TEXT_MAX_CHARS, DECIDE_TEXT_MAX_CHARS):
        assert len(build_input(rec, limit)) <= limit
    text = build_input(record(), CLASSIFY_TEXT_MAX_CHARS)
    assert "SECRET-LOG-LINE" not in text and "test_expiry" not in text
    assert "0xdeadBEEF" not in text and "src/cache.py:Cache.evict" in text
    assert ":88" not in text  # line numbers are not stable across commits
    framed = build_input(rec, 10_000)
    assert "src/m9.py:f9" in framed and "src/m5.py" not in framed  # innermost 4 only
    backend = MockBackend(classify=[cls("concurrency", 0.9)], decide=[("needs_reruns", 0.9)])
    guess(record(), backend, MODELS)
    for _task, _model, texts, _options in backend.seen:
        assert texts == [text]
