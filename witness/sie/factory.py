"""Pick the backend: from the environment, or by name for the CLI.

backend_from_env: SIE_API_KEY set and `sie_sdk` importable -> SIEBackend behind
CachedBackend. Otherwise -> NullBackend (every model unavailable; triage still
runs).

make_backend(kind, ...): the CLI's choice, with a provenance record for
triage.json. "sie" is SIEBackend inside CachedBackend inside BudgetedBackend,
and needs a credit cap and a per-request ceiling.

Choosing a backend makes no network call; the SDK client is built on first use.
"""

import importlib.util
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from witness.redaction import VERSION as REDACTION_VERSION
from witness.sie.backend import Backend, ModelCall, NullBackend
from witness.sie.budget import BudgetedBackend
from witness.sie.cache import DEFAULT_DIR, CachedBackend
from witness.sie.client import SIEBackend
from witness.sie.recorded import FIXTURES, RecordedBackend

BackendKind = Literal["none", "recorded", "sie"]


class BackendError(ValueError):
    """The requested backend cannot be built (missing key, SDK or cap)."""


def sdk_available() -> bool:
    return importlib.util.find_spec("sie_sdk") is not None


def sdk_version() -> str | None:
    """The installed sie_sdk version, or None when it is not importable."""
    if not sdk_available():
        return None
    import importlib.metadata  # imported here: it loads socket (no network module at import)

    try:
        return importlib.metadata.version("sie_sdk")
    except importlib.metadata.PackageNotFoundError:
        return None


def backend_from_env(cache_dir: Path | str | None = None) -> Backend:
    if os.environ.get("SIE_API_KEY") and sdk_available():
        return CachedBackend(SIEBackend(), cache_dir if cache_dir is not None else DEFAULT_DIR)
    return NullBackend()


def make_backend(
    kind: BackendKind,
    max_credits: float | None = None,
    cache_dir: Path | str | None = None,
    max_credits_per_request: float | None = None,
) -> tuple[Backend, dict[str, Any]]:
    """The backend for `kind`, and its provenance (completed by complete_provenance)."""
    provenance: dict[str, Any] = {
        "backend": kind, "sie_sdk_version": sdk_version(),
        "redaction_version": REDACTION_VERSION, "cache_dir": None,
        "max_credits": None, "max_credits_per_request": None,
    }
    if kind == "none":
        return NullBackend(), provenance
    if kind == "recorded":
        provenance["recorded_fixtures"] = str(FIXTURES)
        return RecordedBackend(), provenance
    if kind != "sie":
        raise BackendError(f"unknown backend {kind!r}")
    if max_credits is None or max_credits_per_request is None:
        raise BackendError("the sie backend needs a credit cap and a per-request ceiling")
    if not max_credits > 0 or not max_credits_per_request > 0:
        raise BackendError("the credit cap and the per-request ceiling must be above 0")
    if not os.environ.get("SIE_API_KEY") or not sdk_available():
        raise BackendError("the sie backend needs SIE_API_KEY set and sie_sdk installed")
    folder = Path(cache_dir if cache_dir is not None else DEFAULT_DIR).resolve()
    backend = BudgetedBackend(CachedBackend(SIEBackend(), folder), max_credits,
                              max_credits_per_request)
    provenance |= {"cache_dir": str(folder), "max_credits": float(max_credits),
                   "max_credits_per_request": float(max_credits_per_request)}
    return backend, provenance


def complete_provenance(
    provenance: Mapping[str, Any], backend: Backend, calls: Sequence[ModelCall],
    models: Mapping[str, str],
) -> dict[str, Any]:
    """Add the model ids, the revisions seen in calls and the credits used.

    Revisions come only from calls actually made (no extra network call); a
    configured model that was not called has revision None.
    credits_used: 0.0 for the none and recorded backends (they cannot spend);
    the budget's running total for a budgeted backend; None only when a charge
    is genuinely unknown (the spend became unknown, or an unbudgeted backend).
    """
    seen: dict[str, str | None] = {}
    for call in calls:
        if call.revision is not None or call.model not in seen:
            seen[call.model] = call.revision
    ids = list(dict.fromkeys([*models.values(), *seen]))
    used: float | None
    if hasattr(backend, "credits_used"):
        used = None if getattr(backend, "credits_unknown", True) else backend.credits_used
    elif provenance.get("backend") in ("none", "recorded"):
        used = 0.0  # known zero: these backends make no metered request
    else:
        used = None
    return dict(provenance) | {
        "models": {slot: model for slot, model in models.items()},
        "model_revisions": {model: seen.get(model) for model in ids},
        "credits_used": used,
    }
