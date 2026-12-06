"""CachedBackend: hits, misses on every key part, no input text on disk."""

import pytest
from sie_mocks import CountingBackend, span

from witness.sie.backend import ModelUnavailable, NullBackend
from witness.sie.cache import DEFAULT_DIR, CachedBackend

TEXT = "MOCK user bob@example.org failed"


def files(folder):
    return sorted(p for p in folder.rglob("*") if p.is_file())


def test_repeat_is_a_hit(tmp_path):
    inner = CountingBackend(entities=lambda t: [span(t, "bob@example.org", "email")])
    cached = CachedBackend(inner, tmp_path)
    first, call1 = cached.extract("m", [TEXT])
    second, call2 = cached.extract("m", [TEXT])
    assert inner.calls == 1 and first == second
    assert call1.cached is False and call1.credits == 2.0
    assert call2.cached is True and call2.credits is None  # None on a hit: no new spend
    assert call2.request_id == call1.request_id and call2.revision == "MOCK-rev-1"
    assert call2.latency_s is not None and call2.latency_s != call1.latency_s


def test_cache_files_hold_no_input_text(tmp_path):
    inner = CountingBackend(entities=lambda t: [span(t, "bob@example.org", "email")])
    CachedBackend(inner, tmp_path).extract("m", [TEXT])
    (stored,) = files(tmp_path)
    content = stored.read_text(encoding="utf-8")
    assert "bob@example.org" not in content and "MOCK user" not in content
    assert stored.name.endswith(".json") and not stored.name.startswith(".tmp")


CALLS = {
    "model": lambda c: c.extract("m2", [TEXT]),
    "input": lambda c: c.extract("m", [TEXT + "!"]),
    "entity_types": lambda c: c.extract("m", [TEXT], ["email"]),
    "task_classify": lambda c: c.classify("m", [TEXT], ["a", "b"]),
}


@pytest.mark.parametrize("part", CALLS)
def test_changing_a_key_part_misses(tmp_path, part):
    inner = CountingBackend()
    cached = CachedBackend(inner, tmp_path)
    cached.extract("m", [TEXT])
    CALLS[part](cached)
    assert inner.calls == 2


def test_changing_revision_misses(tmp_path):
    inner = CountingBackend()
    cached = CachedBackend(inner, tmp_path)
    cached.extract("m", [TEXT])
    inner.rev = "MOCK-rev-2"
    _, call = cached.extract("m", [TEXT])
    assert inner.calls == 2 and call.cached is False


def test_changing_preprocessing_misses(tmp_path):
    inner = CountingBackend()
    CachedBackend(inner, tmp_path, preprocessing="p1").extract("m", [TEXT])
    CachedBackend(inner, tmp_path, preprocessing="p2").extract("m", [TEXT])
    assert inner.calls == 2


@pytest.mark.parametrize("first,second", [
    (lambda c: c.classify("m", [TEXT], ["a", "b"]), lambda c: c.classify("m", [TEXT], ["a", "c"])),
    (lambda c: c.classify("m", [TEXT], ["a", "b"]), lambda c: c.decide("m", [TEXT], ["a", "b"])),
    (lambda c: c.decide("m", [TEXT], ["a", "b"]), lambda c: c.decide("m", [TEXT], ["b", "a"])),
    (lambda c: c.embed("m", ["x"]), lambda c: c.embed("m", ["y"])),
    (lambda c: c.rerank("m", "q", ["d"]), lambda c: c.rerank("m", "q2", ["d"])),
    (lambda c: c.rerank("m", "q", ["d"]), lambda c: c.rerank("m", "q", ["d", "e"])),
])
def test_parameters_and_other_tasks_miss(tmp_path, first, second):
    inner = CountingBackend()
    cached = CachedBackend(inner, tmp_path)
    first(cached)
    second(cached)
    assert inner.calls == 2
    first(cached)
    second(cached)
    assert inner.calls == 2  # and each repeat hits


def test_hits_return_equal_results_for_every_task(tmp_path):
    inner = CountingBackend()
    cached = CachedBackend(inner, tmp_path)
    for call in (lambda: cached.classify("m", ["x"], ["a"]), lambda: cached.decide("m", ["x"], ["a"]),
                 lambda: cached.embed("m", ["x"]), lambda: cached.rerank("m", "q", ["d", "e"])):
        assert call()[0] == call()[0]
    assert inner.calls == 4


def test_unknown_revision_bypasses_the_cache(tmp_path):
    inner = CountingBackend(revision=None)
    cached = CachedBackend(inner, tmp_path)
    cached.extract("m", [TEXT])
    _, call = cached.extract("m", [TEXT])
    assert inner.calls == 2 and call.cached is False and files(tmp_path) == []


def test_corrupt_file_is_a_miss_and_is_replaced(tmp_path):
    inner = CountingBackend(entities=lambda t: [span(t, "bob@example.org", "email")])
    cached = CachedBackend(inner, tmp_path)
    cached.extract("m", [TEXT])
    (stored,) = files(tmp_path)
    stored.write_text('{"format": "witness-sie-cache-v1", "result": [[{"start": 0, "end": 999', "utf-8")
    cached.extract("m", [TEXT])
    _, call = cached.extract("m", [TEXT])
    assert inner.calls == 2 and call.cached is True


def test_failures_are_not_cached(tmp_path):
    class Failing(CountingBackend):
        def extract(self, model, texts, entity_types=None):
            return NullBackend().extract(model, texts)

    for inner in (NullBackend(), Failing()):
        with pytest.raises(ModelUnavailable):
            CachedBackend(inner, tmp_path).extract("m", [TEXT])
    assert files(tmp_path) == []


def test_default_directory_is_under_runs():
    assert DEFAULT_DIR.parts == ("runs", "sie-cache")
