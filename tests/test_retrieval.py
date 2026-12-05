"""Retrieval rules. Every backend here is MOCK: a hashing bag-of-words embed and
a token-overlap rerank. They check ordering logic and plumbing only and say
nothing about how well Qwen3 embed/rerank retrieve similar failures."""

import hashlib
import re
from datetime import UTC, datetime, timedelta

import pytest
from conftest import mock_record

from witness.retrieval import (
    HistoryItem,
    build_query_text,
    eligible_history,
    find_similar,
    history_item_from_record,
    match_candidates,
    normalize_line,
    stable_cluster_id,
)
from witness.sie.backend import ModelCall, ModelUnavailable, NullBackend

T0 = datetime(2026, 12, 1, tzinfo=UTC)
REPO, TEST = "mock/repo", "t.py::test_x[3]"
MODELS = {"embed": "MOCK-embed", "rerank": "MOCK-rerank"}


def record(**changes):
    data = {"failure_id": "NOW", "test_id": TEST, "failed_at": T0,
            "error_signature": "AssertionError: assert 3 == 2"}
    return mock_record(**(data | changes))


def item(failure_id, text="AssertionError: assert 3 == 2\nat t.py:test_x",
         hours_before=1, repo=REPO, test_id=TEST, failed_at="auto"):
    when = T0 - timedelta(hours=hours_before) if failed_at == "auto" else failed_at
    return HistoryItem(failure_id, repo, test_id, when, text)


def _tokens(text):
    return re.findall(r"[a-z0-9_]+", text.lower())


class MockRetrievalBackend:
    """MOCK: deterministic fake models. Not model quality."""

    def __init__(self, fail_on=None):
        self.fail_on = fail_on
        self.seen = []

    def _call(self, model, task, items):
        self.seen.append((task, items))
        if self.fail_on == task:
            raise ModelUnavailable(f"MOCK {task} down")

    def embed(self, model, texts):
        self._call(model, "embed", list(texts))
        vectors = []
        for text in texts:
            v = [0.0] * 64
            for token in _tokens(text):
                v[int(hashlib.sha256(token.encode()).hexdigest(), 16) % 64] += 1.0
            vectors.append(v)
        return vectors, ModelCall(model, "MOCK-rev", "embed", len(texts), False)

    def rerank(self, model, query, documents):
        self._call(model, "rerank", list(documents))
        q = set(_tokens(query))
        scores = [len(q & set(_tokens(d))) / len(q | set(_tokens(d))) for d in documents]
        return scores, ModelCall(model, "MOCK-rev", "rerank", len(documents), False)


# --- eligibility -------------------------------------------------------------------

def test_empty_history_is_an_empty_result_not_an_error():
    result = find_similar(record(), [], MockRetrievalBackend(), MODELS)
    assert result.similar_past == [] and result.cluster_id is None
    assert result.error is None and result.calls == [] and result.excluded == {}


def test_future_near_duplicate_is_excluded_and_changes_nothing():
    past = [item("P1", hours_before=5), item("P2", "ValueError: bad\nat t.py:x", 3)]
    future = item("F1", hours_before=-1)  # identical text, one hour later
    for stage in ("auto", "match"):
        without = find_similar(record(), past, MockRetrievalBackend(), MODELS, stage=stage)
        with_f = find_similar(record(), [future, *past], MockRetrievalBackend(), MODELS,
                              stage=stage)
        assert with_f.excluded == {"F1": "future"}
        assert "F1" not in [c.failure_id for c in with_f.candidates]
        assert with_f.similar_past == without.similar_past
        assert with_f.candidates == without.candidates
        assert with_f.cluster_id == without.cluster_id == stable_cluster_id(past[0])


def test_future_item_is_never_sent_to_a_model():
    backend = MockRetrievalBackend()
    find_similar(record(), [item("P1"), item("F1", "FUTURE ONLY", -2)], backend, MODELS)
    assert all("FUTURE ONLY" not in text for _, items in backend.seen for text in items)


def test_exclusion_reasons():
    history = [
        item("NOW"),
        item("R", repo="other/repo"),
        item("P", test_id="t.py::test_x[4]"),  # other parameter case
        item("U", failed_at=None),
        item("N", failed_at=datetime(2026, 11, 30)),  # noqa: DTZ001  # naive: time zone unknown
        item("S", hours_before=0),
        item("OK"),
    ]
    eligible, excluded = eligible_history(record(), history)
    assert [i.failure_id for i in eligible] == ["OK"]
    assert excluded == {"NOW": "self", "R": "other_repo", "P": "other_test",
                        "U": "unknown_time", "N": "unknown_time", "S": "same_time"}


def test_duplicates_are_collapsed_keeping_the_earliest():
    history = [item("A", hours_before=1), item("A", hours_before=4),
               item("B", hours_before=2), item("C", hours_before=2)]  # C = B's text+time
    eligible, excluded = eligible_history(record(), history)
    assert [(i.failure_id, i.failed_at) for i in eligible] == [
        ("A", T0 - timedelta(hours=4)), ("B", T0 - timedelta(hours=2))]
    assert excluded == {"A#2": "duplicate", "C": "duplicate"}


def test_history_order_does_not_matter():
    history = [item("A", hours_before=3), item("B", "ValueError: x", 2), item("C")]
    a = find_similar(record(), history, MockRetrievalBackend(), MODELS)
    b = find_similar(record(), history[::-1], MockRetrievalBackend(), MODELS)
    assert a == b


# --- match stage ----------------------------------------------------------------------

def test_match_stage_keeps_assertion_numbers():
    query = build_query_text(record())
    history = [item("THREE", "AssertionError: assert 3 == 2\nat t.py:test_x", 2),
               item("SEVEN", "AssertionError: assert 7 == 2\nat t.py:test_x", 1)]
    found = match_candidates(query, history)
    assert [c.failure_id for c in found] == ["THREE"]
    assert found[0].stage == "match"


def test_match_stage_hides_addresses_and_paths():
    a = normalize_line("ValueError: <Obj at 0x7f00aa> in /tmp/pytest-1/a.txt")
    b = normalize_line("ValueError: <Obj at 0x7f11bb> in /tmp/pytest-9/a.txt\nmore")
    assert a == b == "ValueError: <Obj at <addr>> in <path>"
    assert normalize_line("assert a/b == 3 / 4") == "assert a/b == 3 / 4"


def test_full_match_ranks_above_message_only_match():
    query = build_query_text(record())  # frame t.py:test_x from mock_record
    history = [item("MSG", "AssertionError: assert 3 == 2\nat other.py:f", 1),
               item("FULL", "AssertionError: assert 3 == 2\nat t.py:test_x", 2)]
    assert [(c.failure_id, c.score) for c in match_candidates(query, history)] == [
        ("FULL", 1.0), ("MSG", 0.8)]


# --- model stage ----------------------------------------------------------------------

def test_mock_embed_and_rerank_order_candidates():
    history = [item("FAR", "ConnectionError: refused\nat src/client.py:Client.send", 3),
               item("NEAR", "AssertionError: assert 3 == 2\nat t.py:test_x", 2),
               item("MID", "AssertionError: assert 7 == 2\nat t.py:test_x", 1)]
    result = find_similar(record(), history, MockRetrievalBackend(), MODELS)
    assert result.error is None and result.method.endswith("/rerank")
    assert [c.failure_id for c in result.candidates] == ["NEAR", "MID", "FAR"]
    assert {c.stage for c in result.candidates} == {"rerank"}
    assert result.similar_past == ["NEAR", "MID", "FAR"]  # threshold None: top-k


def test_k_and_threshold():
    history = [item(f"P{i}", f"AssertionError: assert {i} == 2\nat t.py:test_x", i + 1)
               for i in range(5)]
    result = find_similar(record(), history, MockRetrievalBackend(), MODELS, k=2)
    assert len(result.candidates) == 2
    result = find_similar(record(), history, MockRetrievalBackend(), MODELS, threshold=0.99)
    assert result.similar_past == ["P3"]  # P3's text is the query's text


def test_model_calls_are_recorded():
    backend = MockRetrievalBackend()
    result = find_similar(record(), [item("A"), item("B", "x", 2)], backend, MODELS)
    assert [(c.task, c.items) for c in result.calls] == [("embed", 3), ("rerank", 2)]
    assert [task for task, _ in backend.seen] == ["embed", "rerank"]


@pytest.mark.parametrize("backend, models", [
    (MockRetrievalBackend(fail_on="embed"), MODELS),
    (MockRetrievalBackend(fail_on="rerank"), MODELS),
    (NullBackend(), MODELS),
    (MockRetrievalBackend(), {}),  # slots not configured
    (MockRetrievalBackend(), {"embed": "MOCK-embed"}),
])
def test_model_unavailable_falls_back_to_match(backend, models):
    history = [item("THREE", hours_before=2), item("SEVEN", "AssertionError: assert 7 == 2")]
    result = find_similar(record(), history, backend, models)
    assert result.error is not None and "ModelUnavailable" in result.error
    assert result.method.endswith("/match")
    assert [(c.failure_id, c.stage) for c in result.candidates] == [("THREE", "match")]
    assert result.similar_past == ["THREE"]


def test_partial_calls_are_kept_on_fallback():
    result = find_similar(record(), [item("A")], MockRetrievalBackend(fail_on="rerank"),
                          MODELS)
    assert [c.task for c in result.calls] == ["embed"]


def test_bad_embed_shape_falls_back():
    class Short(MockRetrievalBackend):
        def embed(self, model, texts):
            vectors, call = super().embed(model, texts)
            return vectors[:-1], call
    result = find_similar(record(), [item("A")], Short(), MODELS)
    assert result.error and result.method.endswith("/match")


def test_same_inputs_give_the_same_result():
    history = [item("A", hours_before=3), item("B", "ValueError: x", 2)]
    runs = [find_similar(record(), list(history), MockRetrievalBackend(), MODELS)
            for _ in range(2)]
    assert runs[0] == runs[1]


# --- cluster_id -----------------------------------------------------------------------

def test_cluster_id_is_none_without_supporting_history():
    history = [item("OTHER", "ValueError: nope")]
    assert find_similar(record(), history, MockRetrievalBackend(), MODELS).cluster_id is None


def test_cluster_id_comes_from_the_earliest_eligible_member():
    history = [item("LATE", hours_before=1), item("EARLY", hours_before=9)]
    result = find_similar(record(), history, NullBackend(), MODELS)
    assert result.cluster_id == stable_cluster_id(history[1])


def test_cosine_cluster_links_through_history():
    # MOCK vectors: query ~ B, B ~ A, query not ~ A. A is earliest, so it names the group.
    class Vectors(MockRetrievalBackend):
        def embed(self, model, texts):
            self._call(model, "embed", list(texts))
            table = {"Q": [1.0, 0.0], "B": [1.0, 1.0], "A": [0.0, 1.0]}  # cos 0.71, 0.71, 0
            vectors = [table.get(t.split("\n")[0][-1], [1.0, 0.0]) for t in texts]
            return vectors, ModelCall(model, "MOCK", "embed", len(texts), False)
    history = [item("A", "E: A", 5), item("B", "E: B", 1)]
    result = find_similar(record(error_signature="E: Q", error_type=None), history,
                          Vectors(), MODELS, cluster_threshold=0.7)
    assert result.cluster_id == stable_cluster_id(history[0])


# --- helpers ----------------------------------------------------------------------------

def test_history_item_from_record():
    earlier = record(failure_id="OLD", failed_at=T0 - timedelta(days=1))
    h = history_item_from_record(earlier)
    assert (h.failure_id, h.repo, h.test_id, h.failed_at) == ("OLD", REPO, TEST, earlier.failed_at)
    assert h.text == "AssertionError: assert 3 == 2\nat t.py:test_x"
    assert find_similar(record(), [h], NullBackend(), {}).similar_past == ["OLD"]


def test_query_text_has_no_line_numbers():
    text = build_query_text(record(stack_frames=[
        {"file": "src/a.py", "symbol": "f", "line": 12},
        {"file": "src/a.py", "symbol": "f", "line": 40}]))
    assert text == "AssertionError: assert 3 == 2\nat src/a.py:f"
