"""One-command live check of the SIE layer (run on a machine that reaches SIE).

    SIE_API_KEY=... uv run --with sie-sdk==0.11.6 python -m witness.sie.check

Makes one `superlinked/pii-redact` call on a fixed, made-up, already sanitized
line, then repeats it to show a cache hit. Prints model, revisions, latency,
credits, cached flag and the entity types found. It prints no input text, no
span text and no key, and writes only to a fresh temporary cache directory
(deleted at exit) unless --cache-dir is given. Expect to spend one request's
credits (2 on 5 Dec 2026).
"""

import argparse
import sys
import tempfile

from witness.sie.backend import ModelUnavailable
from witness.sie.cache import CachedBackend
from witness.sie.client import SIEBackend
from witness.sie.factory import sdk_available

MODEL = "superlinked/pii-redact"
# Made up; the same text as the recorded call's item 1 so results can be compared.
TEXT = "Login failed for jane.doe@example.com from 10.0.0.12, token=abc123"


def _line(name: str, call, live: SIEBackend, kinds: list[str]) -> str:
    latency = f"{call.latency_s:.3f}s" if call.latency_s is not None else "n/a"
    return (f"{name}: model={call.model} revision={call.revision} "
            f"execution_revision={live.last_execution_revision if not call.cached else '-'} "
            f"latency={latency} credits={call.credits} cached={call.cached} "
            f"request_id={call.request_id} entity_types={kinds}")


def run(cache_dir: str) -> int:
    live = SIEBackend()
    backend = CachedBackend(live, cache_dir)
    try:
        first, call1 = backend.extract(MODEL, [TEXT])
        print(_line("call 1", call1, live, [e["label"] for e in first[0].entities]))
        second, call2 = backend.extract(MODEL, [TEXT])
        print(_line("call 2", call2, live, [e["label"] for e in second[0].entities]))
    except ModelUnavailable as error:
        print(f"FAILED: {error}")
        return 1
    if backend.revision(MODEL) is None:
        print("FAILED: catalogue revision unknown, so the cache was bypassed")
        return 1
    ok = (not call1.cached) and call2.cached and first == second
    print("cache hit verified" if ok else "FAILED: second call was not a cache hit")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache-dir", help="keep the cache here instead of a temporary folder")
    args = parser.parse_args(argv)
    if not sdk_available():
        print("FAILED: sie_sdk not importable; use uv run --with sie-sdk==0.11.6")
        return 1
    if args.cache_dir:
        return run(args.cache_dir)
    with tempfile.TemporaryDirectory(prefix="witness-sie-check-") as folder:
        return run(folder)


if __name__ == "__main__":
    sys.exit(main())
