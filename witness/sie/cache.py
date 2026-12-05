"""On-disk cache in front of any Backend.

Key: sha256 of a JSON object holding
- the cache format version,
- the model ID and its catalogue revision (from `inner.revision(model)`),
- the task (extract, classify, decide, embed, rerank),
- the input exactly as sent (texts, or query and documents; callers send text
  that has already been through witness.redaction),
- the task parameters (entity types, classes or choices, in the given order),
- the preprocessing version (default: witness.redaction.VERSION).
Changing any of these misses.

When the revision is unknown (the inner backend has no `revision` or returns
None) the cache is bypassed: no read and no write, so an unknown model change
can never be served from disk.

Files are JSON, one per key, written atomically (temporary file + os.replace).
They hold no input text: entity spans are stored as offsets and rebuilt from
the input on a hit (then checked again). The key hash does not reveal the input
but can confirm a guessed input, so the cache stays under runs/ (gitignored).

A hit returns ModelCall(cached=True, latency_s=time to read the file,
credits=None, request_id=the original request's id). credits=None on a hit
means no new spend; the original spend is in the file as `credits`.
An unreadable or invalid file is treated as a miss and replaced.
"""

import hashlib
import json
import os
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from witness.redaction import VERSION as REDACTION_VERSION
from witness.sie import validate
from witness.sie.backend import (
    Backend,
    Classified,
    Extracted,
    ModelCall,
    ModelUnavailable,
)

FORMAT = "witness-sie-cache-v1"
DEFAULT_DIR = Path("runs") / "sie-cache"


def cache_key(*, model: str, revision: str, task: str, inputs: Any, params: Any,
              preprocessing: str) -> str:
    body = {"format": FORMAT, "model": model, "revision": revision, "task": task,
            "inputs": inputs, "params": params, "preprocessing": preprocessing}
    encoded = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class CachedBackend:
    """Backend wrapper that serves repeated calls from `cache_dir`."""

    def __init__(self, inner: Backend, cache_dir: Path | str = DEFAULT_DIR,
                 preprocessing: str = REDACTION_VERSION) -> None:
        self.inner = inner
        self.cache_dir = Path(cache_dir)
        self.preprocessing = preprocessing

    def revision(self, model: str) -> str | None:
        reader = getattr(self.inner, "revision", None)
        return reader(model) if callable(reader) else None

    # -- storage ----------------------------------------------------------

    def _path(self, key: str) -> Path:
        return self.cache_dir / key[:2] / f"{key}.json"

    def _read(self, key: str) -> dict[str, Any] | None:
        try:
            data = json.loads(self._path(key).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("format") == FORMAT else None

    def _write(self, key: str, data: dict[str, Any]) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(data, stream)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    # -- the one code path every task goes through ------------------------

    def _run(self, model: str, task: str, inputs: Any, params: Any,
             call: Callable[[], tuple[Any, ModelCall]],
             dump: Callable[[Any], Any], load: Callable[[Any], Any]) -> tuple[Any, ModelCall]:
        revision = self.revision(model)
        if revision is None:
            return call()
        key = cache_key(model=model, revision=revision, task=task, inputs=inputs,
                        params=params, preprocessing=self.preprocessing)
        started = time.monotonic()
        stored = self._read(key)
        if stored is not None:
            try:
                result = load(stored["result"])
            except (ModelUnavailable, KeyError, TypeError, ValueError):
                result = None
            if result is not None:
                return result, ModelCall(
                    model=model, revision=revision, task=task, items=stored.get("items", 0),
                    cached=True, latency_s=time.monotonic() - started, credits=None,
                    request_id=stored.get("request_id"))
        result, made = call()
        if made.revision not in (None, revision):
            return result, made  # the model changed under us: do not file it under the old key
        self._write(key, {"format": FORMAT, "model": model, "revision": revision, "task": task,
                          "items": made.items, "request_id": made.request_id,
                          "credits": made.credits, "latency_s": made.latency_s,
                          "preprocessing": self.preprocessing, "result": dump(result)})
        return result, made

    # -- Backend protocol -------------------------------------------------

    def extract(self, model: str, texts: Sequence[str],
                entity_types: Sequence[str] | None = None) -> tuple[list[Extracted], ModelCall]:
        texts = list(texts)
        types = list(entity_types) if entity_types else None

        def dump(result: list[Extracted]) -> Any:
            return [[{k: v for k, v in span.items() if k != "text"} for span in item.entities]
                    for item in result]

        def load(rows: Any) -> list[Extracted]:
            rebuilt = [{"entities": [dict(span, text=text[span["start"]:span["end"]])
                                     for span in spans]}
                       for text, spans in zip(texts, rows, strict=True)]
            return validate.entities(texts, rebuilt, types)

        return self._run(model, "extract", texts, {"entity_types": types},
                         lambda: self.inner.extract(model, texts, types), dump, load)

    def _scored(self, task: str, model: str, texts: Sequence[str],
                options: Sequence[str]) -> tuple[list[Classified], ModelCall]:
        texts, options = list(texts), list(options)
        method = getattr(self.inner, task)

        def load(rows: Any) -> list[Classified]:
            if len(rows) != len(texts):
                raise ValueError("count")
            return [Classified([(str(n), float(s)) for n, s in row]) for row in rows]

        return self._run(model, task, texts, {"options": options},
                         lambda: method(model, texts, options),
                         lambda result: [item.scores for item in result], load)

    def classify(self, model: str, texts: Sequence[str],
                 classes: Sequence[str]) -> tuple[list[Classified], ModelCall]:
        return self._scored("classify", model, texts, classes)

    def decide(self, model: str, texts: Sequence[str],
               choices: Sequence[str]) -> tuple[list[Classified], ModelCall]:
        return self._scored("decide", model, texts, choices)

    def embed(self, model: str, texts: Sequence[str]) -> tuple[list[list[float]], ModelCall]:
        texts = list(texts)
        return self._run(model, "embed", texts, {},
                         lambda: self.inner.embed(model, texts), lambda r: r,
                         lambda rows: validate.vectors(len(texts), rows))

    def rerank(self, model: str, query: str,
               documents: Sequence[str]) -> tuple[list[float], ModelCall]:
        documents = list(documents)

        def load(rows: Any) -> list[float]:
            if len(rows) != len(documents):
                raise ValueError("count")
            return [float(v) for v in rows]

        return self._run(model, "rerank", {"query": query, "documents": documents}, {},
                         lambda: self.inner.rerank(model, query, documents), lambda r: r, load)
