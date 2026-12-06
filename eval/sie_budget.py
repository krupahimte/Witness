"""An evaluation-only spending gate around the pinned SDK's HTTP client.

Quote the EXACT encoded request before dispatch. Reserve the conservative quote
even if the call later times out: a missing result is not evidence of no charge.
The ledger holds hashes and usage metadata, never keys, input text or responses.
Use a single sequential trial process/ledger; this is not a distributed wallet.
"""

import hashlib
import json
import threading
from decimal import Decimal
from pathlib import Path
from typing import Any


class BudgetExceeded(RuntimeError):
    pass


class TrialBudget:
    def __init__(self, ledger: Path, max_credits: float = 20, max_requests: int = 5):
        self.path = Path(ledger)
        self.limit = Decimal(str(max_credits))
        if not self.limit.is_finite() or self.limit <= 0 or max_requests < 1:
            raise ValueError("positive finite credit limit and request cap required")
        self.max_requests = max_requests
        self._lock = threading.RLock()
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if (self.data["max_credits"], self.data["max_requests"]) != (str(self.limit), max_requests):
                raise ValueError("do not change limits midway through a trial ledger")
        else:
            self.data = {"version": 1, "max_credits": str(self.limit),
                         "max_requests": max_requests, "reservations": [], "responses": []}
        self._persist()

    @property
    def reserved(self) -> Decimal:
        return sum((Decimal(r.get("settled_credits", r["quoted_credits"]))
                    for r in self.data["reservations"]), Decimal(0))

    def settle(self, ordinal: int, amount: Any, request_id: str | None = None) -> None:
        """Release only the unused part of an authoritative settled charge."""
        actual = Decimal(str(amount))
        with self._lock:
            item = self.data["reservations"][ordinal-1]
            if not actual.is_finite() or actual < 0 or actual > Decimal(item["quoted_credits"]):
                self.data["halted"] = "invalid or above-quote settlement"
                self._persist()
                raise BudgetExceeded("invalid or above-quote settlement; stop trial")
            if "settled_credits" in item and Decimal(item["settled_credits"]) != actual:
                self.data["halted"] = "conflicting settlement"
                self._persist()
                raise BudgetExceeded("conflicting settlement; stop trial")
            item["settled_credits"] = str(actual)
            item["request_id"] = request_id
            self._persist()

    def _persist(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".writing")
        temporary.write_text(json.dumps(self.data, indent=2)+"\n", encoding="utf-8")
        temporary.replace(self.path)

    def reserve(self, endpoint: str, body: bytes, quote: dict) -> int:
        amount = Decimal(str(quote["estimated_credits"]))
        if not amount.is_finite() or amount < 0:
            raise BudgetExceeded("quote has invalid credit amount")
        with self._lock:
            if self.data.get("halted"):
                raise BudgetExceeded("trial halted; inspect authoritative billing before continuing")
            ordinal = len(self.data["reservations"])+1
            if ordinal > self.max_requests or self.reserved+amount > self.limit:
                self.data.setdefault("rejected_quotes", []).append({
                    "endpoint": endpoint, "quoted_credits": str(amount),
                    "reason": "trial ceiling would be exceeded"})
                self._persist()
                raise BudgetExceeded("trial request or credit ceiling reached")
            self.data["reservations"].append({
                "ordinal": ordinal, "endpoint": endpoint,
                "request_sha256": hashlib.sha256(body).hexdigest(),
                "quoted_credits": str(amount),
                "rate_book_version": quote.get("rate_book_version"),
                "rate_book_digest": quote.get("rate_book_digest"),
            })
            self._persist()
            return ordinal

    def attach(self, sdk: Any, *, cache_only: bool = False) -> None:
        """SDK 0.11.6 exposes the httpx client at _client; pin before using.

        The request hook sees final payload defaults/options, so the estimate
        is not a cheaper approximation of the request actually sent.
        """
        def before(request):
            if request.method != "POST":
                return  # catalogue/capacity GETs do not run inference
            endpoint = request.url.path
            if endpoint == "/v1/estimate":
                return  # avoid recursively estimating the estimate itself
            if cache_only:
                raise BudgetExceeded("cache-only verification forbids new inference")
            if not (endpoint.startswith(("/v1/extract/", "/v1/encode/", "/v1/score/"))
                    or endpoint == "/v1/chat/completions"):
                self.data.setdefault("blocked", []).append({"endpoint": endpoint,
                                                            "reason": "unapproved endpoint"})
                self._persist()
                raise BudgetExceeded("unapproved metered endpoint in bounded trial")
            with self._lock:
                if len(self.data["reservations"]) >= self.max_requests:
                    raise BudgetExceeded("trial request cap reached")
                body = request.read()
                try:
                    if "msgpack" in request.headers.get("content-type", ""):
                        import msgpack  # optional SDK dependency, never needed by offline scoring
                        payload = msgpack.unpackb(body, raw=False, strict_map_key=False)
                    else:
                        payload = json.loads(body)
                    # JSON serialization must be lossless for this text-only
                    # trial. Binary/image payloads are deliberately unsupported.
                    json.dumps(payload, allow_nan=False)
                    quote = sdk.estimate(endpoint, payload, timeout=20)
                except Exception as error:
                    self.data.setdefault("blocked", []).append({
                        "endpoint": endpoint, "reason": "preflight failed",
                        "error_class": type(error).__name__})
                    self._persist()
                    raise BudgetExceeded(f"preflight failed ({type(error).__name__}); no dispatch") from None
                request.extensions["witness_trial_ordinal"] = self.reserve(endpoint, body, quote)

        def after(response):
            ordinal = response.request.extensions.get("witness_trial_ordinal")
            if ordinal is not None:
                with self._lock:
                    self.data["responses"].append({"ordinal": ordinal,
                                                   "http_status": response.status_code})
                    self._persist()
                    # Header metadata is authoritative even if application-level
                    # response validation later fails. Unknown charges keep the
                    # entire quote reserved. No response text is persisted.
                    import sys
                    parser = getattr(sys.modules[type(sdk).__module__], "parse_request_metadata", None)
                    meta = parser(response.headers) if callable(parser) else None
                    if meta and "credits_debited" in meta:
                        self.settle(ordinal, meta.get("credits_debited_decimal", meta["credits_debited"]),
                                    meta.get("id"))

        sdk._client.event_hooks.setdefault("request", []).append(before)
        sdk._client.event_hooks.setdefault("response", []).append(after)


def read_key_file(path: Path) -> str:
    """Read only the named entry; never echo a malformed line or its value."""
    values = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.strip().startswith("SIE_API_KEY="):
            values.append(line.split("=", 1)[1].strip().strip('"').strip("'"))
    if len(values) != 1 or not values[0]:
        raise ValueError("local key file needs exactly one nonempty SIE_API_KEY entry")
    return values[0]
