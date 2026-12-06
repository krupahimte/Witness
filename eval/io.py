"""Strict JSONL boundaries and content-addressed prediction snapshots."""

import hashlib
import json
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


def read_jsonl(path: Path, model: type[T]) -> list[T]:
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(model.model_validate_json(line))
        except ValueError as error:
            raise ValueError(f"{path.name}:{number}: {error}") from error
    return rows


def unique(rows: list[T], key: str) -> dict[str, T]:
    found = {}
    for row in rows:
        value = getattr(row, key)
        if value in found:
            raise ValueError(f"duplicate {key}: {value}")
        found[value] = row
    return found


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_jsonl(path: Path, rows: list[BaseModel]) -> None:
    """Exclusive creation: rerunning a method must not replace frozen output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as output:
        for row in rows:
            output.write(row.model_dump_json() + "\n")


def freeze(paths: list[Path], output: Path) -> dict:
    """Neutral filenames only: snapshots must not reveal private machine paths."""
    if len({p.name for p in paths}) != len(paths):
        raise ValueError("snapshot inputs must have distinct basenames")
    snapshot = {p.name: digest(p) for p in paths}
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as file:
        json.dump(snapshot, file, sort_keys=True, indent=2)
        file.write("\n")
    return snapshot


def verify_snapshot(snapshot: Path, paths: list[Path]) -> None:
    expected = json.loads(snapshot.read_text(encoding="utf-8"))
    actual = {p.name: digest(p) for p in paths}
    if len(actual) != len(paths) or actual != expected:
        raise ValueError("frozen inputs changed or snapshot membership differs")
