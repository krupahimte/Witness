"""MOCK SIE pieces for tests. Nothing here is a real model output.

The MOCK SDK client returns copies of the RECORDED pii-redact response (real),
optionally corrupted by a test; all other responses are invented for shape
checks and are labelled MOCK.
"""

import copy
import json
from pathlib import Path

from witness.sie.backend import Classified, Extracted, ModelCall

RECORDED = Path(__file__).parents[1] / "fixtures" / "sie_recorded"
PII_MODEL = "superlinked/pii-redact"
REQUEST = json.loads((RECORDED / "pii-redact-request.json").read_text(encoding="utf-8"))
RESPONSE = json.loads((RECORDED / "pii-redact-response.json").read_text(encoding="utf-8"))
TEXTS = REQUEST["texts"]


class MockSDKClient:
    """MOCK stand-in for sie_sdk.SIEClient: records calls, returns canned data."""

    last_model_revision = "MOCK-execution-revision"
    last_retry_count = 0

    def __init__(self, extract=None, encode=None, score=None, error=None):
        self.calls = []
        self._extract = extract if extract is not None else copy.deepcopy(RESPONSE)
        self._encode, self._score, self._error = encode, score, error

    def get_model(self, model):
        self.calls.append(("get_model", model))
        return {"name": model, "revision": "MOCK-rev-1", "dims": {"dense": 3}}

    def _answer(self, name, value, args, kwargs):
        self.calls.append((name, args, kwargs))
        if self._error is not None:
            raise self._error
        return copy.deepcopy(value)

    def extract(self, *args, **kwargs):
        return self._answer("extract", self._extract, args, kwargs)

    def encode(self, *args, **kwargs):
        return self._answer("encode", self._encode, args, kwargs)

    def score(self, *args, **kwargs):
        return self._answer("score", self._score, args, kwargs)


class CountingBackend:
    """MOCK backend that counts calls; its revision can be changed by a test."""

    def __init__(self, revision="MOCK-rev-1", entities=None):
        self.rev = revision
        self.calls = 0
        self.entities = entities  # callable(text) -> list of spans, MOCK

    def revision(self, model):
        return self.rev

    def _call(self, model, task, items):
        self.calls += 1
        return ModelCall(model=model, revision=self.rev, task=task, items=items,
                         cached=False, latency_s=0.5, credits=2.0,
                         request_id=f"MOCK-{self.calls}")

    def extract(self, model, texts, entity_types=None):
        spans = self.entities or (lambda text: [])
        return [Extracted(spans(t)) for t in texts], self._call(model, "extract", len(texts))

    def classify(self, model, texts, classes):
        rows = [Classified([(c, 0.5) for c in classes]) for _ in texts]
        return rows, self._call(model, "classify", len(texts))

    def decide(self, model, texts, choices):
        rows = [Classified([(c, 0.5) for c in choices]) for _ in texts]
        return rows, self._call(model, "decide", len(texts))

    def embed(self, model, texts):
        return [[0.1, 0.2, 0.3] for _ in texts], self._call(model, "embed", len(texts))

    def rerank(self, model, query, documents):
        return [float(i) for i in range(len(documents))], self._call(model, "rerank",
                                                                       len(documents))


def span(text, value, kind, score=0.9):
    """A MOCK entity for `value` inside `text`."""
    start = text.index(value)
    return {"text": value, "label": kind, "score": score, "start": start,
            "end": start + len(value)}
