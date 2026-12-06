"""Person B: similar past failures for `similar_past` and `cluster_id`.

Rules (kept from Wave 0):
- filter by repo and exact test_id (with parameters) BEFORE ranking;
- only history strictly earlier than `record.failed_at`; unknown time is excluded;
- never return the record itself or duplicate evidence;
- empty history gives an empty result, not an error.
Similar text alone never establishes a common cause.

Stages (see docs/retrieval.md):
- "match": no models. Exact match of the normalized signature (exception class
  + first message line with addresses, paths and UUIDs hidden). Numbers are
  kept, so `assert 3 == 2` and `assert 7 == 2` stay different.
- "cosine" then "rerank": embed the query and every eligible text with the
  `embed` slot, keep the cosine top-k, reorder them with the `rerank` slot.
  Any ModelUnavailable falls back to "match" and sets `error`.
"""

import hashlib
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from witness.schemas import FailureRecord
from witness.sie.backend import Backend, ModelCall, ModelUnavailable
from witness.sie.models import EMBED, RERANK, model_for
from witness.signature import from_record

METHOD_VERSION = "retrieval-1"

MAX_MESSAGE_CHARS = 300  # first message line, after normalization
MAX_FRAMES = 8           # innermost repo frames kept in the text
MATCH_FULL = 1.0         # same type, message and stable frames
MATCH_MESSAGE = 0.8      # same type and message, frames differ or are missing

Stage = Literal["auto", "match"]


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


# --- text -------------------------------------------------------------------

_HEX = re.compile(r"0x[0-9a-fA-F]+")
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
# Absolute paths only (/tmp/x, C:\x, \\host\x); relative names such as a/b stay.
_ABS_PATH = re.compile(r"(?<![\w.<])(?:[A-Za-z]:)?[/\\][\w.\-/\\]*[\w\-]")
_TYPE = re.compile(r"^[A-Za-z_][\w.]*$")


def normalize_line(message: str) -> str:
    """First line with run-specific values hidden. Numbers are NOT hidden:
    assertion operands are what tells two assertion failures apart."""
    line = message.splitlines()[0] if message else ""
    line = _UUID.sub("<uuid>", line)
    line = _HEX.sub("<addr>", line)
    line = _ABS_PATH.sub("<path>", line)
    return " ".join(line.split())[:MAX_MESSAGE_CHARS]


def build_query_text(record: FailureRecord) -> str:
    """Sanitized text for one failure: 'Type: message' then 'at file:symbol'
    lines (outermost first, innermost MAX_FRAMES, no line numbers)."""
    signature = from_record(record)
    message = normalize_line(signature.message)
    if signature.error_type:
        head = f"{signature.error_type}: {message}" if message else signature.error_type
    else:
        head = normalize_line(record.error_signature)
    frames: list[str] = []
    for frame in record.stack_frames:
        step = f"at {frame.file}:{frame.symbol}"
        if not frames or frames[-1] != step:
            frames.append(step)
    return "\n".join([head, *frames[-MAX_FRAMES:]])


def history_item_from_record(record: FailureRecord) -> HistoryItem:
    """An earlier FailureRecord as something retrieval can compare against."""
    return HistoryItem(
        failure_id=record.failure_id,
        repo=record.repo,
        test_id=record.test_id,
        failed_at=record.failed_at,
        text=build_query_text(record),
    )


def signature_key(text: str) -> tuple[str | None, str]:
    """(short exception class, normalized message) read from a text's first line."""
    head = normalize_line(text)
    kind, sep, message = head.partition(": ")
    if sep and _TYPE.match(kind):
        return kind.rsplit(".", 1)[-1], message
    if _TYPE.match(head):
        return head.rsplit(".", 1)[-1], ""
    return None, head


def _frames(text: str) -> tuple[str, ...]:
    return tuple(line for line in text.splitlines()[1:] if line.startswith("at "))


# --- eligibility --------------------------------------------------------------

def _order(item: HistoryItem) -> tuple:
    known = item.failed_at is not None and item.failed_at.tzinfo is not None
    return (not known, item.failed_at.timestamp() if known else 0.0, item.failure_id,
            item.text)


def eligible_history(
    record: FailureRecord, history: Sequence[HistoryItem]
) -> tuple[list[HistoryItem], dict[str, str]]:
    """Split history into eligible items (earliest first) and excluded reasons.

    Reasons: self, other_repo, other_test, unknown_time (None or naive datetime),
    future, same_time, duplicate (same failure_id, or same text and time; the
    earliest is kept). A second exclusion under an id already used gets the key
    '<failure_id>#<n>'. The result does not depend on the order of `history`.
    """
    eligible: list[HistoryItem] = []
    dropped: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    seen_text_time: set[tuple[str, datetime]] = set()

    for item in sorted(history, key=_order):
        if item.failure_id == record.failure_id:
            reason = "self"
        elif item.repo != record.repo:
            reason = "other_repo"
        elif item.test_id != record.test_id:
            reason = "other_test"
        elif item.failed_at is None or item.failed_at.tzinfo is None:
            reason = "unknown_time"
        elif item.failed_at > record.failed_at:
            reason = "future"
        elif item.failed_at == record.failed_at:
            reason = "same_time"
        elif item.failure_id in seen_ids or (item.text, item.failed_at) in seen_text_time:
            reason = "duplicate"
        else:
            eligible.append(item)
            seen_ids.add(item.failure_id)
            seen_text_time.add((item.text, item.failed_at))
            continue
        dropped.append((item.failure_id, reason))

    excluded: dict[str, str] = {}
    for failure_id, reason in dropped:
        key, n = failure_id, 1
        while key in excluded or key in seen_ids:
            n += 1
            key = f"{failure_id}#{n}"
        excluded[key] = reason
    return eligible, excluded


# --- stages ---------------------------------------------------------------------

def _rank(scored: list[tuple[HistoryItem, float]]) -> list[tuple[HistoryItem, float]]:
    # Highest score first; ties: more recent first, then failure_id.
    return sorted(scored, key=lambda p: (-p[1], -p[0].failed_at.timestamp(),
                                         p[0].failure_id))


def match_score(query_text: str, text: str) -> float:
    """Baseline similarity: MATCH_FULL, MATCH_MESSAGE or 0.0."""
    if signature_key(query_text) != signature_key(text):
        return 0.0
    frames = _frames(query_text)
    return MATCH_FULL if frames and frames == _frames(text) else MATCH_MESSAGE


def match_candidates(
    query_text: str, eligible: Sequence[HistoryItem], k: int = 10
) -> list[Candidate]:
    """Stage "match": eligible items with the same normalized signature."""
    scored = [(item, match_score(query_text, item.text)) for item in eligible]
    ranked = _rank([p for p in scored if p[1] > 0])[:k]
    return [Candidate(item.failure_id, score, "match") for item, score in ranked]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def _check_vectors(vectors: list[list[float]], count: int) -> None:
    if len(vectors) != count:
        raise ModelUnavailable(f"embed returned {len(vectors)} vectors for {count} texts")
    dims = {len(v) for v in vectors}
    if len(dims) != 1 or 0 in dims:
        raise ModelUnavailable("embed returned vectors of different or zero length")
    if not all(math.isfinite(x) for v in vectors for x in v):
        raise ModelUnavailable("embed returned a non-finite value")


def _check_scores(scores: list[float], count: int) -> None:
    if len(scores) != count or not all(math.isfinite(s) for s in scores):
        raise ModelUnavailable(f"rerank returned {len(scores)} scores for {count} documents")


# --- cluster_id -------------------------------------------------------------------

def stable_cluster_id(item: HistoryItem) -> int:
    """A stable integer from a group's earliest member (60 bits of sha256)."""
    digest = hashlib.sha256(f"{item.repo}\n{item.test_id}\n{item.failure_id}".encode())
    return int(digest.hexdigest()[:15], 16)


def _group_earliest(
    linked_to_query: list[int], links: dict[int, set[int]], eligible: Sequence[HistoryItem]
) -> int | None:
    """Earliest eligible member of the query's connected group, or None."""
    if not linked_to_query:
        return None
    group, todo = set(linked_to_query), list(linked_to_query)
    while todo:
        for j in links.get(todo.pop(), ()):
            if j not in group:
                group.add(j)
                todo.append(j)
    earliest = min(group, key=lambda i: _order(eligible[i]))
    return stable_cluster_id(eligible[earliest])


def _cluster_by_signature(query_text: str, eligible: Sequence[HistoryItem]) -> int | None:
    # Same signature key is an equivalence, so the group is everyone with the
    # query's key; no links between history items are needed.
    key = signature_key(query_text)
    same = [i for i, item in enumerate(eligible) if signature_key(item.text) == key]
    return _group_earliest(same, {}, eligible)


def _cluster_by_cosine(
    vectors: list[list[float]], eligible: Sequence[HistoryItem], threshold: float
) -> int | None:
    query, rest = vectors[0], vectors[1:]
    direct = [i for i, v in enumerate(rest) if _cosine(query, v) >= threshold]
    links = {
        i: {j for j in range(len(rest)) if j != i and _cosine(rest[i], rest[j]) >= threshold}
        for i in range(len(rest))
    }
    return _group_earliest(direct, links, eligible)


# --- entry point ------------------------------------------------------------------

def _select(candidates: list[Candidate], threshold: float | None) -> list[str]:
    if threshold is None:
        return [c.failure_id for c in candidates]
    return [c.failure_id for c in candidates if c.score >= threshold]


def find_similar(
    record: FailureRecord,
    history: Sequence[HistoryItem],
    backend: Backend,
    models: dict[str, str],
    *,
    k: int = 10,
    threshold: float | None = None,
    cluster_threshold: float | None = None,
    stage: Stage = "auto",
) -> RetrievalResult:
    """Similar earlier failures of the same test in the same repo.

    k: candidates kept after cosine (and in the match stage).
    threshold: minimum final score for `similar_past`; None keeps the ordered
        top-k. It applies to the final stage's scores (rerank, or match after a
        fallback: 1.0 / 0.8). Freeze it on development data, never tune it on
        the cases being reported.
    cluster_threshold: cosine level that links failures for `cluster_id`; None
        groups by exact normalized signature instead (also used on fallback).
    stage: "auto" tries the models then falls back; "match" is the baseline only.
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    eligible, excluded = eligible_history(record, history)
    if not eligible:
        return RetrievalResult(excluded=excluded, method=f"{METHOD_VERSION}/none")

    query = build_query_text(record)
    calls: list[ModelCall] = []

    def baseline(error: str | None) -> RetrievalResult:
        candidates = match_candidates(query, eligible, k)
        return RetrievalResult(
            similar_past=_select(candidates, threshold),
            cluster_id=_cluster_by_signature(query, eligible),
            candidates=candidates,
            excluded=excluded,
            method=f"{METHOD_VERSION}/match",
            calls=calls,
            error=error,
        )

    if stage == "match":
        return baseline(None)

    try:
        texts = [item.text for item in eligible]
        vectors, call = backend.embed(model_for(models, EMBED), [query, *texts])
        calls.append(call)
        _check_vectors(vectors, len(texts) + 1)
        cosine = [(item, _cosine(vectors[0], v)) for item, v in zip(eligible, vectors[1:])]
        top = _rank(cosine)[:k]

        scores, call = backend.rerank(
            model_for(models, RERANK), query, [item.text for item, _ in top]
        )
        calls.append(call)
        _check_scores(scores, len(top))
        reranked = _rank([(item, float(s)) for (item, _), s in zip(top, scores)])
    except ModelUnavailable as exc:
        return baseline(f"ModelUnavailable: {exc}; used match stage")

    candidates = [Candidate(item.failure_id, score, "rerank") for item, score in reranked]
    if cluster_threshold is None:
        cluster_id = _cluster_by_signature(query, eligible)
    else:
        cluster_id = _cluster_by_cosine(vectors, eligible, cluster_threshold)
    return RetrievalResult(
        similar_past=_select(candidates, threshold),
        cluster_id=cluster_id,
        candidates=candidates,
        excluded=excluded,
        method=f"{METHOD_VERSION}/rerank",
        calls=calls,
        error=None,
    )
