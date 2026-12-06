"""Decide whether a rerun failed the same way as the original failure.

Pure functions: no I/O, no models. A matching exception type alone is never
enough, because two unrelated AssertionErrors are not the same failure.
"""

import re
from dataclasses import dataclass, field
from typing import Literal

from witness.schemas import FailureRecord, RunResult

Match = Literal["match", "message_match", "different", "cant_tell"]

_TYPE = re.compile(r"^[A-Za-z_][\w.]*$")
_HEX = re.compile(r"0x[0-9a-fA-F]+")


@dataclass(frozen=True)
class Frame:
    file: str    # relative to the repo root
    symbol: str  # function name, ideally qualified, such as Cache.evict
    line: int


@dataclass(frozen=True)
class Signature:
    error_type: str | None  # such as AssertionError or requests.ConnectionError
    message: str = ""       # first line only
    frames: tuple[Frame, ...] = field(default_factory=tuple)  # outermost first


def from_record(record: FailureRecord) -> Signature:
    """Read the original failure. error_signature looks like 'Type: message'."""
    head, _, message = record.error_signature.partition(": ")
    frames = tuple(Frame(f.file, f.symbol, f.line) for f in record.stack_frames)
    if record.error_type is not None:  # given exactly; no need to guess
        if head.strip() != record.error_type:
            message = record.error_signature  # the text has no "Type: " prefix
        return Signature(record.error_type, message.strip(), frames)
    error_type = head.strip() if _TYPE.match(head.strip()) else None
    return Signature(error_type, message.strip(), frames)


def from_run(result: RunResult) -> Signature | None:
    """A failed rerun's details, or None if it did not fail or has none."""
    found = result.failure_signature
    if result.outcome != "failed" or found is None:
        return None
    frames = tuple(Frame(f.file, f.symbol, f.line) for f in found.frames)
    return Signature(found.error_type, found.message, frames)


def normalize_message(message: str) -> str:
    """First line, with memory addresses hidden. Numbers stay (decision D46):
    'assert 7 == 2' is a different symptom from 'assert 3 == 2'."""
    message = _HEX.sub("<addr>", message.splitlines()[0] if message else "")
    return " ".join(message.split())


def _same_type(a: str, b: str) -> bool:
    # One side may give only the class name: ConnectionError vs
    # requests.exceptions.ConnectionError.
    if "." in a and "." in b:
        return a == b
    return a.rsplit(".", 1)[-1] == b.rsplit(".", 1)[-1]


def _same_frame(original: Frame, rerun: Frame) -> bool:
    symbol_ok = rerun.symbol == original.symbol or rerun.symbol.endswith(
        "." + original.symbol
    )
    return (original.file, original.line) == (rerun.file, rerun.line) and symbol_ok


def _appears_in_order(original: tuple[Frame, ...], rerun: tuple[Frame, ...]) -> bool:
    steps = iter(rerun)
    return all(any(_same_frame(want, got) for got in steps) for want in original)


def compare(original: Signature, rerun: Signature) -> Match:
    """Compare a rerun's failure with the original failure."""
    if original.error_type is None or rerun.error_type is None:
        return "cant_tell"
    if not _same_type(original.error_type, rerun.error_type):
        return "different"
    first, second = normalize_message(original.message), normalize_message(rerun.message)
    if original.frames:
        if not rerun.frames:
            return "cant_tell"
        if not _appears_in_order(original.frames, rerun.frames):
            return "different"
        # Same place, but a changed value is a changed symptom (D46).
        return "different" if first and second and first != second else "match"
    if not first or not second:
        return "cant_tell"
    return "message_match" if first == second else "different"


def same_failure(a: Signature, b: Signature) -> bool:
    """Two reruns failed the same way: same type and the same full path."""
    return (
        a.error_type is not None
        and a.error_type == b.error_type
        and bool(a.frames)
        and a.frames == b.frames
    )
