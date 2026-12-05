"""The model interface every SIE-using module codes against (Wave 0 contract).

Four task shapes cover the planned models:

| Task     | Planned model (from the 5 Dec model list)       | Used for                    |
|----------|-------------------------------------------------|-----------------------------|
| extract  | superlinked/pii-redact, fastino/gliner2-*       | PII spans, ambiguous fields |
| classify | knowledgator/gliclass-instruct-large-v1.0       | category_guess              |
| decide   | fastino/GLiNER2.5-Decide                        | decide route                |
| embed    | Qwen/Qwen3-Embedding-4B                         | similar past failures       |
| rerank   | Qwen/Qwen3-Reranker-0.6B                        | rerank candidates           |

Model IDs come from `rules.yaml` `models:` (Person B's lines), never from code.
Every call returns a `ModelCall` so cost and cache use can be reported.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence


class ModelUnavailable(RuntimeError):
    """No backend, no network, a failed call, or a response that failed checks.

    Callers must catch this and take the conservative route: keep the
    deterministic extraction and leave the model fields empty.
    """


@dataclass(frozen=True)
class ModelCall:
    """What one backend call cost. None means not measured, never zero."""

    model: str
    revision: str | None
    task: str
    items: int
    cached: bool
    latency_s: float | None = None
    credits: float | None = None
    request_id: str | None = None


@dataclass(frozen=True)
class Extracted:
    """Entity spans for one text, offsets into that text."""

    entities: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class Classified:
    """Class scores for one text, highest first."""

    scores: list[tuple[str, float]] = field(default_factory=list)


class Backend(Protocol):
    """One method per task. Each returns per-item results plus the call record."""

    def extract(
        self, model: str, texts: Sequence[str], entity_types: Sequence[str] | None = None
    ) -> tuple[list[Extracted], ModelCall]: ...

    def classify(
        self, model: str, texts: Sequence[str], classes: Sequence[str]
    ) -> tuple[list[Classified], ModelCall]: ...

    def decide(
        self, model: str, texts: Sequence[str], choices: Sequence[str]
    ) -> tuple[list[Classified], ModelCall]: ...

    def embed(
        self, model: str, texts: Sequence[str]
    ) -> tuple[list[list[float]], ModelCall]: ...

    def rerank(
        self, model: str, query: str, documents: Sequence[str]
    ) -> tuple[list[float], ModelCall]: ...


class NullBackend:
    """The default: every model is unavailable. Triage must still work."""

    def _refuse(self, model: str) -> Any:
        raise ModelUnavailable(f"no SIE backend configured (asked for {model})")

    def extract(self, model, texts, entity_types=None):  # noqa: ANN001
        return self._refuse(model)

    def classify(self, model, texts, classes):  # noqa: ANN001
        return self._refuse(model)

    def decide(self, model, texts, choices):  # noqa: ANN001
        return self._refuse(model)

    def embed(self, model, texts):  # noqa: ANN001
        return self._refuse(model)

    def rerank(self, model, query, documents):  # noqa: ANN001
        return self._refuse(model)
