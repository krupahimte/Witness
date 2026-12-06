"""Person B: similar past failures for `similar_past` and `cluster_id`.

Wave 0 stub. Rules the real version must keep:
- filter by repo and exact test_id (with parameters) BEFORE ranking;
- only history strictly earlier than `record.failed_at`; unknown time is excluded;
- never return the record itself or duplicate evidence;
- empty history gives an empty result, not an error.
Similar text alone never establishes a common cause.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Sequence

from witness.schemas import FailureRecord
from witness.sie.backend import Backend, ModelCall

METHOD_VERSION = "retrieval-stub-0"


@dataclass(frozen=True)
class HistoryItem:
    """One earlier failure that retrieval may compare against."""

    failure_id: str
    repo: str
    test_id: str
    failed_at: datetime | None
    text: str  # sanitized: type + meaningful message + stable code context


@dataclass(frozen=True)
class Candidate:
    failure_id: str
    score: float
    stage: str  # "match", "cosine" or "rerank"


@dataclass(frozen=True)
class RetrievalResult:
    similar_past: list[str] = field(default_factory=list)
    cluster_id: int | None = None
    candidates: list[Candidate] = field(default_factory=list)
    excluded: dict[str, str] = field(default_factory=dict)  # failure_id -> reason
    method: str = METHOD_VERSION
    calls: list[ModelCall] = field(default_factory=list)
    error: str | None = None


def find_similar(
    record: FailureRecord,
    history: Sequence[HistoryItem],
    backend: Backend,
    models: dict[str, str],
) -> RetrievalResult:
    """Stub: nothing retrieved."""
    return RetrievalResult(error="retrieval not implemented")
