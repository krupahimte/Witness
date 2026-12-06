"""A credit cap in front of any Backend, with a ledger of every attempt.

BudgetedBackend(inner, max_credits, max_credits_per_request):

- Before a call it assumes the worst: each metered request may cost up to
  `max_credits_per_request` (a ceiling the caller supplies; SIE reports a
  request's price only after it runs, and Witness has no price table). A call
  is refused with ModelUnavailable unless
      credits_used + requests * max_credits_per_request <= max_credits.
  decide() sends one request per text; every other task sends one request.
- Once any attempt ends without a known charge (credits not reported, or a
  failure that reported none) the spend is unknown and every later call is
  refused: the cap can no longer be checked.
- A cache hit (ModelCall.cached) spends nothing. The check still runs before a
  call, because whether it will hit is not known in advance.

The ledger holds one entry per call that reached the inner backend (cache hits
included) and one per call the budget refused. Each entry: model, task, items,
requests, request_id, credits (charged, if reported), cached, error, refused,
over_ceiling (credits charged above the ceiling), credits_used_after.
"""

from collections.abc import Callable, Sequence
from typing import Any

from witness.sie.backend import Backend, ModelCall, ModelUnavailable


class BudgetedBackend:
    """Backend wrapper that never knowingly lets spend pass `max_credits`."""

    def __init__(self, inner: Backend, max_credits: float,
                 max_credits_per_request: float) -> None:
        if not max_credits > 0:
            raise ValueError("max_credits must be above 0")
        if not max_credits_per_request > 0:
            raise ValueError("max_credits_per_request must be above 0")
        self.inner = inner
        self.max_credits = float(max_credits)
        self.max_credits_per_request = float(max_credits_per_request)
        self.credits_used = 0.0
        self.credits_unknown = False
        self.ledger: list[dict[str, Any]] = []

    def revision(self, model: str) -> str | None:
        reader = getattr(self.inner, "revision", None)
        return reader(model) if callable(reader) else None

    def _entry(self, model: str, task: str, items: int, requests: int,
               **fields: Any) -> None:
        entry = {"model": model, "task": task, "items": items, "requests": requests,
                 "request_id": None, "credits": None, "cached": False, "error": None,
                 "refused": False, "over_ceiling": False} | fields
        entry["credits_used_after"] = None if self.credits_unknown else self.credits_used
        self.ledger.append(entry)

    def _charge(self, credits: float | None) -> None:
        if credits is None:
            self.credits_unknown = True
        else:
            self.credits_used += credits

    def _run(self, model: str, task: str, items: int, requests: int,
             call: Callable[[], tuple[Any, ModelCall]]) -> tuple[Any, ModelCall]:
        worst = requests * self.max_credits_per_request
        reason = None
        if self.credits_unknown:
            reason = "spend so far is unknown, so the cap cannot be checked"
        elif self.credits_used + worst > self.max_credits:
            reason = (f"{self.credits_used:g} used + up to {worst:g} for this call "
                      f"would pass the cap of {self.max_credits:g}")
        if reason is not None:
            self._entry(model, task, items, requests, refused=True, error=reason)
            raise ModelUnavailable(f"SIE credit cap: {reason}")
        try:
            result, made = call()
        except Exception as error:
            request_id, credits = getattr(error, "request_meta", (None, None))
            self._charge(credits)
            self._entry(model, task, items, requests, request_id=request_id,
                        credits=credits, error=f"{type(error).__name__}: {error}",
                        over_ceiling=credits is not None and credits > worst)
            raise
        if not made.cached:
            self._charge(made.credits)
        self._entry(model, task, items, requests, request_id=made.request_id,
                    credits=None if made.cached else made.credits, cached=made.cached,
                    over_ceiling=made.credits is not None and made.credits > worst)
        return result, made

    def extract(self, model: str, texts: Sequence[str],
                entity_types: Sequence[str] | None = None):  # noqa: ANN201
        texts = list(texts)
        return self._run(model, "extract", len(texts), 1,
                         lambda: self.inner.extract(model, texts, entity_types))

    def classify(self, model: str, texts: Sequence[str], classes: Sequence[str]):  # noqa: ANN201
        texts = list(texts)
        return self._run(model, "classify", len(texts), 1,
                         lambda: self.inner.classify(model, texts, classes))

    def decide(self, model: str, texts: Sequence[str], choices: Sequence[str]):  # noqa: ANN201
        texts = list(texts)
        return self._run(model, "decide", len(texts), max(len(texts), 1),
                         lambda: self.inner.decide(model, texts, choices))

    def embed(self, model: str, texts: Sequence[str]):  # noqa: ANN201
        texts = list(texts)
        return self._run(model, "embed", len(texts), 1,
                         lambda: self.inner.embed(model, texts))

    def rerank(self, model: str, query: str, documents: Sequence[str]):  # noqa: ANN201
        documents = list(documents)
        return self._run(model, "rerank", len(documents), 1,
                         lambda: self.inner.rerank(model, query, documents))
