"""RECORDED backend: replays real SIE responses captured on 5 Dec 2026.

For tests and offline demo replay only. It serves exactly what was recorded
(fixtures/sie_recorded/) and raises ModelUnavailable for any other model, text,
entity-type list or task. Responses pass the same checks as live ones.

A replay spends nothing, so `credits` is None; the recorded request's spend is
kept in `recorded_credits`. Request ids are prefixed "RECORDED:".
"""

import json
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from witness.sie import validate
from witness.sie.backend import Extracted, ModelCall, ModelUnavailable

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "sie_recorded"


class RecordedBackend:
    """RECORDED replay of fixtures/sie_recorded. Not a model."""

    def __init__(self, directory: Path = FIXTURES) -> None:
        directory = Path(directory)
        catalogue = json.loads((directory / "models.json").read_text(encoding="utf-8"))
        self._revisions = {m["name"]: m.get("revision") for m in catalogue}
        request = json.loads((directory / "pii-redact-request.json").read_text(encoding="utf-8"))
        response = json.loads((directory / request["response"]).read_text(encoding="utf-8"))
        self.recorded_texts: list[str] = list(request["texts"])
        # Validate once on load: a fixture that fails the live checks is unusable.
        checked = validate.entities(self.recorded_texts, response)
        request_id, self.recorded_credits = validate.request_meta(response)
        self._request_id = f"RECORDED:{request_id}"
        self._extract = {(request["model"], text): result
                         for text, result in zip(self.recorded_texts, checked, strict=True)}

    def revision(self, model: str) -> str | None:
        return self._revisions.get(model)

    def _missing(self, model: str, task: str) -> Any:
        raise ModelUnavailable(f"RECORDED: no recorded {task} response for {model}")

    def extract(self, model: str, texts: Sequence[str],
                entity_types: Sequence[str] | None = None) -> tuple[list[Extracted], ModelCall]:
        started = time.monotonic()
        if entity_types:
            return self._missing(model, "extract with entity types")
        out = []
        for text in texts:
            if (model, text) not in self._extract:
                return self._missing(model, "extract")
            out.append(self._extract[(model, text)])
        call = ModelCall(model=model, revision=self.revision(model), task="extract",
                         items=len(out), cached=False, latency_s=time.monotonic() - started,
                         credits=None, request_id=self._request_id)
        return out, call

    def classify(self, model, texts, classes):
        return self._missing(model, "classify")

    def decide(self, model, texts, choices):
        return self._missing(model, "decide")

    def embed(self, model, texts):
        return self._missing(model, "embed")

    def rerank(self, model, query, documents):
        return self._missing(model, "rerank")
