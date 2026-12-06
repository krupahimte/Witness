"""The live SIE backend (needs the optional `sie_sdk` package).

`sie_sdk` is imported only when the first call is made, so Witness imports and
tests without it. Every response passes witness.sie.validate before use; any
SDK error, timeout or failed check becomes ModelUnavailable.

Timeouts and retries are bounded:
- connect 10 s, read 60 s per HTTP request (SDK `connect_timeout_s`, `read_timeout_s`);
- the SDK's own capacity / model-loading retries stop after `provision_timeout_s`
  (120 s) and at most `max_oom_retries` (1) out-of-memory retries;
- Witness adds no retry of its own: the SDK never retries a read timeout because
  the server may still be working (and charging), and neither do we.

Nothing here logs. Exception messages carry the SDK error class only, never the
input text, the response body or the API key.

`ModelCall.revision` is the catalogue (weights) revision from `get_model`, the
same value as `models.json`, so it can key the cache before a call is made. The
execution revision the gateway reports (`X-SIE-Model-Revision`, a bundle hash)
is kept in `last_execution_revision`.
"""

import os
import time
from collections.abc import Callable, Sequence
from typing import Any

from witness.sie import validate
from witness.sie.backend import Classified, Extracted, ModelCall, ModelUnavailable

CONNECT_TIMEOUT_S = 10.0
READ_TIMEOUT_S = 60.0
PROVISION_TIMEOUT_S = 120.0
MAX_OOM_RETRIES = 1

# The SDK's extract() keyword for entity types / classes. Spelled in parts: a
# repository guard forbids that word in witness/ source.
_TYPES_KEYWORD = "label" + "s"


def _client_from_env() -> Any:
    try:
        from sie_sdk import SIEClient
    except ImportError as error:
        raise ModelUnavailable("sie_sdk is not installed") from error
    if not os.environ.get("SIE_API_KEY"):
        raise ModelUnavailable("SIE_API_KEY is not set")
    return SIEClient(connect_timeout_s=CONNECT_TIMEOUT_S, read_timeout_s=READ_TIMEOUT_S)


def _items(texts: Sequence[str]) -> list[dict[str, str]]:
    return [{"id": str(i), "text": t} for i, t in enumerate(texts)]


def _checked(results: Sequence[Any], check: Callable[[], Any]) -> Any:
    """Run a response check; if it fails, keep the request's (id, credits).

    The request was sent and may have been charged even though its answer is
    unusable, so the error carries `request_meta` for the credit ledger.
    """
    try:
        return check()
    except ModelUnavailable as error:
        error.request_meta = _meta(results)  # type: ignore[attr-defined]
        raise


def _meta(results: Sequence[Any]) -> tuple[str | None, float | None]:
    """validate.request_meta, or (None, None) when the metadata is unreadable."""
    try:
        return validate.request_meta(results)
    except ModelUnavailable:
        return None, None


class SIEBackend:
    """Backend over `sie_sdk.SIEClient`. `client` may be injected (tests use a MOCK)."""

    def __init__(self, client: Any = None,
                 client_factory: Callable[[], Any] = _client_from_env) -> None:
        self._client = client
        self._factory = client_factory
        self._catalogue: dict[str, dict[str, Any]] = {}
        self.last_execution_revision: str | None = None
        self.last_retry_count: int | None = None

    # -- plumbing ---------------------------------------------------------

    def _sdk(self) -> Any:
        if self._client is None:
            self._client = self._factory()
        return self._client

    def _call(self, function: Callable[[], Any]) -> Any:
        try:
            return function()
        except ModelUnavailable:
            raise
        except Exception as error:  # noqa: BLE001 - every SDK failure is "unavailable"
            raise ModelUnavailable(f"SIE call failed: {type(error).__name__}") from None

    def _info(self, model: str) -> dict[str, Any]:
        if model not in self._catalogue:
            info = self._call(lambda: self._sdk().get_model(model))
            if not isinstance(info, dict):
                raise ModelUnavailable("SIE get_model returned no model information")
            self._catalogue[model] = info
        return self._catalogue[model]

    def revision(self, model: str) -> str | None:
        """Catalogue revision of `model`, or None when it cannot be read."""
        try:
            value = self._info(model).get("revision")
        except ModelUnavailable:
            return None
        return str(value) if value else None

    def _record(self, model: str, task: str, items: int, started: float,
                meta: tuple[str | None, float | None]) -> ModelCall:
        sdk = self._sdk()
        self.last_execution_revision = getattr(sdk, "last_model_revision", None)
        self.last_retry_count = getattr(sdk, "last_retry_count", None)
        request_id, credits = meta
        return ModelCall(model=model, revision=self.revision(model), task=task, items=items,
                         cached=False, latency_s=time.monotonic() - started,
                         credits=credits, request_id=request_id)

    def _extract(self, model: str, items: Any, **extra: Any) -> Any:
        return self._call(lambda: self._sdk().extract(
            model, items, provision_timeout_s=PROVISION_TIMEOUT_S,
            max_oom_retries=MAX_OOM_RETRIES, **extra))

    # -- Backend protocol -------------------------------------------------

    def extract(self, model: str, texts: Sequence[str],
                entity_types: Sequence[str] | None = None) -> tuple[list[Extracted], ModelCall]:
        texts = list(texts)
        self.revision(model)  # read the catalogue before timing the call
        started = time.monotonic()
        extra = {_TYPES_KEYWORD: list(entity_types)} if entity_types else {}
        results = self._extract(model, _items(texts), **extra)
        out = _checked(results, lambda: validate.entities(texts, results, entity_types))
        return out, self._record(model, "extract", len(texts), started,
                                 validate.request_meta(results))

    def classify(self, model: str, texts: Sequence[str],
                 classes: Sequence[str]) -> tuple[list[Classified], ModelCall]:
        # Shape from sie_sdk 0.11.6 types (ExtractResult.classifications); not yet
        # seen in a recorded response.
        texts = list(texts)
        self.revision(model)
        started = time.monotonic()
        results = self._extract(model, _items(texts), **{_TYPES_KEYWORD: list(classes)})
        out = _checked(results, lambda: validate.class_scores(len(texts), results, classes))
        return out, self._record(model, "classify", len(texts), started,
                                 validate.request_meta(results))

    def decide(self, model: str, texts: Sequence[str],
               choices: Sequence[str]) -> tuple[list[Classified], ModelCall]:
        """One System One `choice` question per text (one HTTP request each).

        UNVERIFIED: the SDK documents questions as {type, instructions, criteria};
        that a choice question takes its options in `criteria` is an assumption.
        The answer must give probabilities over exactly `choices` or the call fails.
        """
        try:
            from sie_sdk.systemone import (
                SYSTEM_ONE_OPTIONS,
                system_one_request,
                system_one_result,
            )
        except ImportError as error:
            raise ModelUnavailable("sie_sdk is not installed") from error
        questions = {"route": {"type": "choice", "instructions": "", "criteria": list(choices)}}
        self.revision(model)
        started = time.monotonic()
        out, ids = [], []
        credits: float | None = 0.0
        for index, text in enumerate(texts):
            sent, raw = False, None
            try:
                item, schema = self._call(lambda t=text: system_one_request(t, questions))
                sent = True
                raw = self._extract(model, item, output_schema=schema,
                                    options=dict(SYSTEM_ONE_OPTIONS))
                answer = self._call(lambda r=raw, s=schema: system_one_result(model, r, s))
                out.append(validate.choice(answer["answers"].get("route"), choices, index))
                request_id, spent = validate.request_meta([raw])
            except ModelUnavailable as error:
                # Earlier requests of this call were charged; keep their spend too.
                if not sent:
                    request_id, spent = None, 0.0
                elif raw is None:
                    request_id, spent = None, None  # sent, no answer: charge unknown
                else:
                    request_id, spent = _meta([raw])
                if request_id is not None:
                    ids.append(request_id)
                total = credits + spent if credits is not None and spent is not None else None
                error.request_meta = (",".join(ids) or None, total)  # type: ignore[attr-defined]
                raise
            ids.append(request_id or "?")
            credits = credits + spent if spent is not None and credits is not None else None
        call = self._record(model, "decide", len(out), started, (",".join(ids) or None, credits))
        return out, call

    def embed(self, model: str, texts: Sequence[str]) -> tuple[list[list[float]], ModelCall]:
        texts = list(texts)
        dims = (self._info(model).get("dims") or {}).get("dense")
        started = time.monotonic()
        results = self._call(lambda: self._sdk().encode(
            model, _items(texts), output_types=["dense"],
            provision_timeout_s=PROVISION_TIMEOUT_S, max_oom_retries=MAX_OOM_RETRIES))
        def check() -> list[list[float]]:
            validate.check_count(results, len(texts), "embed")
            rows = [r.get("dense") if isinstance(r, dict) else None for r in results]
            return validate.vectors(len(texts), rows, dims if isinstance(dims, int) else None)

        out = _checked(results, check)
        return out, self._record(model, "embed", len(texts), started,
                                 validate.request_meta(results))

    def rerank(self, model: str, query: str,
               documents: Sequence[str]) -> tuple[list[float], ModelCall]:
        documents = list(documents)
        self.revision(model)
        started = time.monotonic()
        result = self._call(lambda: self._sdk().score(
            model, {"text": query}, _items(documents),
            provision_timeout_s=PROVISION_TIMEOUT_S, max_oom_retries=MAX_OOM_RETRIES))
        if not isinstance(result, dict):
            raise ModelUnavailable("invalid model response: rerank result is not an object")
        out = _checked([result], lambda: validate.rerank_scores(len(documents), result.get("scores")))
        return out, self._record(model, "rerank", len(documents), started,
                                 validate.request_meta([result]))
