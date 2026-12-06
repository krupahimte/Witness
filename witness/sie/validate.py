"""Checks every model response must pass before Witness uses it.

A response that fails any check raises ModelUnavailable, so callers fall back to
the deterministic path. Messages name the check and the item index only, never
the input text or the span.
"""

import math
from collections.abc import Mapping, Sequence
from typing import Any

from witness.sie.backend import Classified, Extracted, ModelUnavailable


def _bad(message: str) -> ModelUnavailable:
    return ModelUnavailable(f"invalid model response: {message}")


def _score(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _bad(f"{where}: score is not a number")
    value = float(value)
    if not 0.0 <= value <= 1.0:
        raise _bad(f"{where}: score outside [0, 1]")
    return value


def check_count(results: Sequence[Any], expected: int, what: str) -> None:
    if not isinstance(results, Sequence) or len(results) != expected:
        got = len(results) if isinstance(results, Sequence) else type(results).__name__
        raise _bad(f"{what}: {got} results for {expected} inputs")


def _ids(results: Sequence[Mapping[str, Any]]) -> None:
    """Items are sent with ids "0", "1", ...; an echoed id must match its position."""
    for index, result in enumerate(results):
        echoed = result.get("id")
        if echoed is not None and str(echoed) != str(index):
            raise _bad(f"item {index}: id {echoed!r} out of order")


def entities(texts: Sequence[str], results: Sequence[Any],
             entity_types: Sequence[str] | None = None) -> list[Extracted]:
    """Entity spans: offsets inside the text, span text equal to text[start:end]."""
    check_count(results, len(texts), "extract")
    _ids(results)
    allowed = set(entity_types) if entity_types else None
    out = []
    for index, (text, result) in enumerate(zip(texts, results, strict=True)):
        if not isinstance(result, Mapping):
            raise _bad(f"item {index}: not an object")
        if result.get("error"):
            raise _bad(f"item {index}: the model reported an item error")
        spans = result.get("entities")
        if not isinstance(spans, list):
            raise _bad(f"item {index}: entities missing")
        kept = []
        for number, span in enumerate(spans):
            where = f"item {index} entity {number}"
            if not isinstance(span, Mapping):
                raise _bad(f"{where}: not an object")
            start, end = span.get("start"), span.get("end")
            if not (isinstance(start, int) and isinstance(end, int)
                    and not isinstance(start, bool) and not isinstance(end, bool)
                    and 0 <= start < end <= len(text)):
                raise _bad(f"{where}: offsets outside the text")
            if span.get("text") != text[start:end]:
                raise _bad(f"{where}: span text differs from text[start:end]")
            kind = span.get("label")
            if not isinstance(kind, str) or not kind:
                raise _bad(f"{where}: no entity type")
            if allowed is not None and kind not in allowed:
                raise _bad(f"{where}: entity type was not requested")
            kept.append({"text": text[start:end], "label": kind,
                         "score": _score(span.get("score"), where),
                         "start": start, "end": end})
        out.append(Extracted(kept))
    return out


def class_scores(count: int, results: Sequence[Any], classes: Sequence[str],
                 *, field: str = "classifications") -> list[Classified]:
    """Class scores: only requested classes, each at most once, scores in [0, 1]."""
    check_count(results, count, "classify")
    _ids(results)
    allowed = set(classes)
    out = []
    for index, result in enumerate(results):
        if not isinstance(result, Mapping) or result.get("error"):
            raise _bad(f"item {index}: missing or item error")
        rows = result.get(field)
        if not isinstance(rows, list):
            raise _bad(f"item {index}: {field} missing")
        seen: dict[str, float] = {}
        for row in rows:
            name = row.get("label") if isinstance(row, Mapping) else None
            if name not in allowed:
                raise _bad(f"item {index}: class was not requested")
            if name in seen:
                raise _bad(f"item {index}: class repeated")
            seen[name] = _score(row.get("score"), f"item {index}")
        out.append(Classified(sorted(seen.items(), key=lambda pair: -pair[1])))
    return out


def choice(answer: Any, choices: Sequence[str], index: int) -> Classified:
    """One decision answer: probabilities over exactly the requested choices."""
    probabilities = answer.get("probabilities") if isinstance(answer, Mapping) else None
    if not isinstance(probabilities, Mapping) or set(probabilities) != set(choices):
        raise _bad(f"item {index}: choice probabilities do not match the choices")
    scores = {name: _score(p, f"item {index}") for name, p in probabilities.items()}
    return Classified(sorted(scores.items(), key=lambda pair: -pair[1]))


def vectors(count: int, rows: Sequence[Any], dims: int | None = None) -> list[list[float]]:
    """Embeddings: one per input, same length (and the catalogue length when known), finite."""
    check_count(rows, count, "embed")
    out: list[list[float]] = []
    for index, row in enumerate(rows):
        values = row.tolist() if hasattr(row, "tolist") else row
        if not isinstance(values, list) or not values:
            raise _bad(f"item {index}: no vector")
        try:
            values = [float(v) for v in values]
        except (TypeError, ValueError):
            raise _bad(f"item {index}: vector is not numeric") from None
        if not all(math.isfinite(v) for v in values):
            raise _bad(f"item {index}: vector is not finite")
        expected = dims if dims is not None else (len(out[0]) if out else None)
        if expected is not None and len(values) != expected:
            raise _bad(f"item {index}: {len(values)} dimensions, expected {expected}")
        out.append(values)
    return out


def rerank_scores(count: int, entries: Any) -> list[float]:
    """Reranker scores in input order: every document scored exactly once, finite.

    Reranker scores are not assumed to be probabilities, so [0, 1] is not checked.
    """
    if not isinstance(entries, list) or len(entries) != count:
        raise _bad(f"rerank: scores for {len(entries) if isinstance(entries, list) else 0}"
                   f" of {count} documents")
    scores: dict[int, float] = {}
    for entry in entries:
        try:
            position = int(entry["item_id"])
            value = float(entry["score"])
        except (KeyError, TypeError, ValueError):
            raise _bad("rerank: unreadable score entry") from None
        if position in scores or not 0 <= position < count or not math.isfinite(value):
            raise _bad("rerank: score entries do not cover the documents once")
        scores[position] = value
    return [scores[position] for position in range(count)]


def request_meta(results: Sequence[Any]) -> tuple[str | None, float | None]:
    """(request id, credits) of one HTTP request.

    The SDK repeats request-scoped metadata on every item of a batch, so credits
    are read once, not summed per item. All items must name the same request.
    """
    metas = [r.get("request") for r in results if isinstance(r, Mapping)]
    metas = [m for m in metas if isinstance(m, Mapping)]
    if not metas:
        return None, None
    ids = {m.get("id") for m in metas}
    if len(ids) != 1:
        raise _bad("items name different requests")
    first = metas[0]
    credits = first.get("credits_debited_decimal", first.get("credits_debited"))
    try:
        credits = float(credits) if credits is not None else None
    except (TypeError, ValueError):
        credits = None
    return first.get("id"), credits
