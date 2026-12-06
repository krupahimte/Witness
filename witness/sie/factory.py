"""Pick the backend from the environment.

SIE_API_KEY set and `sie_sdk` importable -> SIEBackend behind CachedBackend.
Otherwise -> NullBackend (every model unavailable; triage still runs).
Choosing a backend makes no network call; the SDK client is built on first use.
"""

import importlib.util
import os
from pathlib import Path

from witness.sie.backend import Backend, NullBackend
from witness.sie.cache import DEFAULT_DIR, CachedBackend
from witness.sie.client import SIEBackend


def sdk_available() -> bool:
    return importlib.util.find_spec("sie_sdk") is not None


def backend_from_env(cache_dir: Path | str | None = None) -> Backend:
    if os.environ.get("SIE_API_KEY") and sdk_available():
        return CachedBackend(SIEBackend(), cache_dir if cache_dir is not None else DEFAULT_DIR)
    return NullBackend()
