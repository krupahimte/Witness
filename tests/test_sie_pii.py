"""Model PII step, RECORDED backend and model slots."""

import pytest
from sie_mocks import PII_MODEL, RESPONSE, TEXTS, CountingBackend, span

from witness.redaction import redact
from witness.sie.backend import ModelUnavailable, NullBackend
from witness.sie.models import KEYS, model_for
from witness.sie.pii import CHUNK_CHARS, chunks, model_redact
from witness.sie.recorded import RecordedBackend

MODELS = {"pii": PII_MODEL}


# -- RECORDED backend -------------------------------------------------------

def test_recorded_backend_reproduces_the_real_response():
    results, call = RecordedBackend().extract(PII_MODEL, TEXTS)
    expected = [[{k: v for k, v in e.items() if k != "bbox"} for e in item["entities"]]
                for item in RESPONSE]
    assert [r.entities for r in results] == expected
    assert call.revision == "1fcf13e85f4eef5394e1fcd406cf2ca9ea82351d"
    assert call.request_id.startswith("RECORDED:") and call.credits is None
    assert RecordedBackend().recorded_credits == 2.0


@pytest.mark.parametrize("call", [
    lambda b: b.extract(PII_MODEL, ["not recorded"]),
    lambda b: b.extract("fastino/gliner2-large-v1", TEXTS),
    lambda b: b.extract(PII_MODEL, TEXTS, ["email address"]),
    lambda b: b.classify(PII_MODEL, TEXTS, ["a"]),
    lambda b: b.decide(PII_MODEL, TEXTS, ["a"]),
    lambda b: b.embed("Qwen/Qwen3-Embedding-4B", TEXTS),
    lambda b: b.rerank("Qwen/Qwen3-Reranker-0.6B", "q", TEXTS),
])
def test_recorded_backend_refuses_anything_not_recorded(call):
    with pytest.raises(ModelUnavailable, match="RECORDED"):
        call(RecordedBackend())


# -- model slots ------------------------------------------------------------

def test_model_for():
    assert model_for(MODELS, "pii") == PII_MODEL
    assert set(KEYS) == {"pii", "extract", "classify", "decide", "embed", "rerank"}
    for models in (None, {}, {"pii": ""}):
        with pytest.raises(ModelUnavailable):
            model_for(models, "pii")
    with pytest.raises(KeyError):
        model_for(MODELS, "piii")


# -- PII step ---------------------------------------------------------------

def test_recorded_spans_become_typed_placeholders():
    text, counts, call = model_redact(TEXTS[1], RecordedBackend(), MODELS)
    assert text == ("Login failed for <redacted:pii-email-address> from "
                    "<redacted:pii-ip-address>, <redacted:pii-unique-identifier>")
    assert counts == {"pii_email_address": 1, "pii_ip_address": 1, "pii_unique_identifier": 1}
    assert call.model == PII_MODEL


def test_recorded_text_without_entities_is_unchanged():
    result = model_redact(TEXTS[0], RecordedBackend(), MODELS)
    assert result.text == TEXTS[0] and result.counts == {} and result.error is None


@pytest.mark.parametrize("backend,models", [
    (NullBackend(), MODELS),
    (RecordedBackend(), {}),           # slot not configured
    (RecordedBackend(), None),
    (RecordedBackend(), MODELS),       # locally redacted text was never recorded
])
def test_unavailable_model_returns_the_local_text(backend, models):
    local = redact(TEXTS[1]).text
    result = model_redact(local, backend, models)
    text, counts, call = result
    assert text == local and counts == {} and call is None
    assert result.error.startswith("model PII redaction skipped")


def test_local_placeholders_are_left_alone():
    local = redact("MOCK token=abc123 from 10.0.0.12").text
    assert "<redacted:secret>" in local
    backend = CountingBackend(entities=lambda t: [  # MOCK spans
        span(t, "token=<redacted:secret>", "unique identifier"),
        span(t, "10.0.0.12", "ip address")])
    text, counts, _ = model_redact(local, backend, MODELS)
    assert text == "MOCK token=<redacted:secret> from <redacted:pii-ip-address>"
    assert counts == {"pii_ip_address": 1}


def test_numbers_on_assertion_lines_are_kept():
    log = ("E   assert 4155550123 == 4155550124\n"
           "phone on file 4155550123\n"
           "AssertionError: expected 42 got 7")
    def spans(t):  # MOCK: the model flags every number
        out, start = [], 0
        for value in ("4155550123", "4155550124", "4155550123", "42", "7"):
            start = t.index(value, start)
            out.append({"text": value, "label": "phone number", "score": 0.9,
                        "start": start, "end": start + len(value)})
            start += len(value)
        return out
    text, counts, _ = model_redact(log, CountingBackend(entities=spans), MODELS)
    assert text.splitlines() == ["E   assert 4155550123 == 4155550124",
                                 "phone on file <redacted:pii-phone-number>",
                                 "AssertionError: expected 42 got 7"]
    assert counts == {"pii_kept_assertion_number": 4, "pii_phone_number": 1}


def test_low_scores_and_overlaps_are_ignored():
    log = "MOCK alice@example.org"
    backend = CountingBackend(entities=lambda t: [  # MOCK
        span(t, "alice@example.org", "email address", 0.95),
        span(t, "alice", "person", 0.8),
        span(t, "MOCK", "organization", 0.2)])
    text, counts, _ = model_redact(log, backend, MODELS)
    assert text == "MOCK <redacted:pii-email-address>" and counts == {"pii_email_address": 1}


def test_mismatched_span_from_an_unchecked_backend_changes_nothing():
    backend = CountingBackend(entities=lambda t: [  # MOCK: wrong offsets
        {"text": "x", "label": "person", "score": 0.9, "start": 0, "end": 3}])
    result = model_redact("MOCK abc", backend, MODELS)
    assert result.text == "MOCK abc" and result.counts == {} and "does not match" in result.error


def test_long_text_is_chunked_and_offsets_map_back():
    lines = [f"line {i} contact u{i}@example.net" for i in range(40)]
    log = "\n".join(lines)
    seen = []
    def spans(t):  # MOCK
        seen.append(t)
        return [span(t, v, "email address") for v in t.split() if "@" in v]
    text, counts, call = model_redact(log, CountingBackend(entities=spans), MODELS)
    assert len(seen) > 1 and all(len(piece) <= CHUNK_CHARS for piece in seen)
    assert "".join(seen) == log and call.items == len(seen)
    assert counts == {"pii_email_address": 40}
    assert text.splitlines()[7] == "line 7 contact <redacted:pii-email-address>"


def test_chunks_cover_text_exactly():
    text = "x" * 700 + "\n" + "word " * 100
    pieces = chunks(text, 300)
    assert "".join(p for _, p in pieces) == text
    assert all(text[o:o + len(p)] == p and len(p) <= 300 for o, p in pieces)
