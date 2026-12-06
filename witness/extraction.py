"""Promote one failed historical observation into A's FailureRecord.

Deterministic code only: no model calls. Each observation either becomes an
Episode (a validated FailureRecord plus the metadata that FailureRecord's
strict schema cannot hold) or a Blocked row that names every reason.

Frames follow A's probe convention so the matcher can compare them: files
relative to the repository root with '/' separators, 1-based lines, outermost
call first, repository files only. A frame without a verifiable symbol is
omitted rather than guessed.

Run: python -m witness.extraction normalized.jsonl --output DIR
     [--identity-map map.json] [--repo-root PATH]
"""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal

from pydantic import Field, TypeAdapter, ValidationError

from witness.ingestion.models import Provenance, Sha256, TestExecutionRecord
from witness.redaction import VERSION as REDACTION_VERSION
from witness.redaction import redact
from witness.schemas import Contract, FailureRecord, NonEmpty, StackFrame, TestId

VERSION = "extraction-v1"
MESSAGE_LIMIT = 500    # same cut-off as A's probe, so messages compare equally
LOG_LIMIT = 4000       # characters of redacted traceback kept, from the end
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
REPO_MARKER = "<repo>/"  # what redaction leaves in place of the checkout root

_TYPE = re.compile(r"^[A-Za-z_][\w.]*$")
_LOCATION = re.compile(
    r"^(?P<path>(?:[A-Za-z]:[\\/])?[^:<>\"|?*\r\n]+?\.pyw?):(?P<line>\d+):(?: (?P<rest>.*))?$"
)
_NATIVE = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+), in (?P<symbol>\S+)')
_DEF = re.compile(r"^>?\s*(?:async\s+)?def\s+(?P<name>[A-Za-z_]\w*)\s*\(")
_CHAIN = re.compile(
    r"^(?:The above exception was the direct cause of the following exception:"
    r"|During handling of the above exception, another exception occurred:)\s*$"
)
_ENVIRONMENT_DIRS = {"site-packages", "dist-packages", ".venv", "venv", ".tox", ".nox"}


class Episode(Contract):
    """A FailureRecord with its source evidence. Only record goes to A."""

    record: FailureRecord
    execution_id: Sha256
    reported_identity: NonEmpty
    identity_source: Literal["pytest_node_id", "verified_mapping"]
    identity_evidence: NonEmpty | None = None
    failed_at_source: Literal["observation_timestamp", "testsuite_start"]
    provenance: Provenance
    frames_omitted: int = Field(ge=0)
    redactions: dict[NonEmpty, int] = Field(default_factory=dict)
    log_truncated: bool
    extractor: NonEmpty = VERSION
    redactor: NonEmpty = REDACTION_VERSION


class Blocked(Contract):
    """An observation that could not be promoted, kept with every reason."""

    execution_id: Sha256
    reported_identity: NonEmpty
    reasons: list[NonEmpty] = Field(min_length=1)


class IdentityMapping(Contract):
    """A reviewed link from a reported JUnit identity to an exact pytest node."""

    identity: NonEmpty
    node_id: TestId
    evidence: NonEmpty


def episode_id(execution_id: str) -> str:
    """Stable failure_id: the same observation always gives the same episode."""
    digest = hashlib.sha256(f"witness-episode-v1:{execution_id}".encode()).hexdigest()
    return f"wx-{digest[:24]}"


def _final_exception(text: str) -> list[str]:
    """Lines of the last exception in a chained traceback."""
    lines = text.splitlines()
    starts = [index for index, line in enumerate(lines) if _CHAIN.match(line.strip())]
    return lines[starts[-1] + 1:] if starts else lines


def _relative_path(path: str, repo_root: str | None) -> str | None:
    """A repository-relative '/' path, or None for files outside the repository."""
    path = path.strip().replace("\\", "/")
    if path.startswith(REPO_MARKER):       # the checkout root, already redacted
        path = path[len(REPO_MARKER):]
    elif PureWindowsPath(path).is_absolute() or path.startswith("/"):
        if not repo_root:
            return None
        root = repo_root.replace("\\", "/").rstrip("/")
        if not path.casefold().startswith(root.casefold() + "/"):
            return None
        path = path[len(root) + 1:]
    parts = PurePosixPath(path.removeprefix("./")).parts
    if not parts or ".." in parts or parts[0].startswith("<"):
        return None
    if any(part.casefold() in _ENVIRONMENT_DIRS for part in parts):
        return None
    return "/".join(parts)


def parse_frames(traceback: str, repo_root: str | None = None) -> tuple[list[StackFrame], int]:
    """Frames of the final exception, outermost first, plus how many were omitted.

    Supports pytest's long and short styles and Python's native traceback.
    """
    found: list[tuple[str, int, str | None]] = []
    entry: list[str] = []
    for line in _final_exception(traceback):
        if native := _NATIVE.match(line):
            found.append((native["path"], int(native["line"]), native["symbol"]))
            continue
        location = _LOCATION.match(line)
        if location is None or line.startswith((" ", "E ", ">")):
            entry.append(line)
            continue
        rest = location["rest"] or ""
        if rest.startswith("in "):          # short style names the function
            symbol = rest[3:].strip() or None
        else:                               # long style: the entry's def line
            symbol = next(
                (match["name"] for source in entry
                 if not source.startswith("E ") and (match := _DEF.match(source))),
                None,
            )
        found.append((location["path"], int(location["line"]), symbol))
        entry = []

    frames, omitted = [], 0
    for path, line, symbol in found:
        relative = _relative_path(path, repo_root)
        if relative is None:
            continue                       # outside the repository: not a frame
        if not symbol or line < 1:
            omitted += 1                   # in the repository but unverifiable
            continue
        try:
            frames.append(StackFrame(file=relative, symbol=symbol, line=line))
        except ValidationError:
            omitted += 1
    return frames, omitted


def parse_exception(
    message: str | None, traceback: str | None, reported_type: str | None
) -> tuple[str | None, str]:
    """Exception type and first message line, without normalizing any values."""
    lines = _final_exception(traceback or "")
    error_type = None
    for line in reversed(lines):           # long style ends 'path:N: TypeName'
        location = _LOCATION.match(line)
        if location and location["rest"] and _TYPE.match(location["rest"].strip()):
            error_type = location["rest"].strip()
            break
    error_lines = [line[1:].strip() for line in lines if line.startswith("E ")]
    first = (message or "").splitlines()[0].strip() if message else ""
    if not first and error_lines:
        first = error_lines[0]
    if not first:                          # native style: last line 'Type: message'
        first = next((line.strip() for line in reversed(lines) if line.strip()), "")
    head, separator, rest = first.partition(": ")
    if error_type is None:
        if reported_type and _TYPE.match(reported_type.strip()):
            error_type = reported_type.strip()
        elif separator and _TYPE.match(head.strip()):
            error_type = head.strip()
    if error_type and separator and head.strip().rsplit(".", 1)[-1] == error_type.rsplit(".", 1)[-1]:
        first = rest
    elif error_type and first.strip() == error_type:
        first = ""
    return error_type, first.strip()[:MESSAGE_LIMIT]


def junit_error_phase(observation: TestExecutionRecord) -> str | None:
    """Blocked reason for a JUnit <error> or unrecognized-status row, else None.

    pytest writes 'failed on setup with ...', 'failed on teardown with ...',
    'collection failure' or 'internal error' in the message; anything else
    (other producers) keeps the error visible without guessing its phase.
    """
    status = observation.source_metadata.get("xml_status")
    if status == "unrecognized-status":
        return "unrecognized_status"
    if status != "error":
        return None
    attributes = observation.source_metadata.get("xml_status_attributes")
    message = attributes.get("message") if isinstance(attributes, dict) else None
    if isinstance(message, str):
        if message.startswith("failed on setup with "):
            return "setup_error"
        if message.startswith("failed on teardown with "):
            return "teardown_error"
        if message == "collection failure":
            return "collection_error"
        if message == "internal error":
            return "internal_error"
    return "error_phase_unknown"


def _event_time(observation: TestExecutionRecord) -> tuple[datetime | None, str | None, str | None]:
    if observation.timestamp is not None:
        return observation.timestamp, "observation_timestamp", None
    raw = observation.source_metadata.get("testsuite_timestamp")
    if not isinstance(raw, str) or not raw:
        return None, None, "no event time: the source gives neither a test nor a suite timestamp"
    try:
        moment = datetime.fromisoformat(raw)
    except ValueError:
        return None, None, f"unreadable suite timestamp {raw!r}"
    if moment.tzinfo is None:
        return None, None, f"suite timestamp {raw!r} has no time zone"
    return moment, "testsuite_start", None


def extract(
    observation: TestExecutionRecord,
    *,
    identity_map: dict[str, IdentityMapping] | None = None,
    repo_root: str | None = None,
) -> Episode | Blocked:
    """Promote one observation, or explain every reason it cannot be promoted."""
    reasons: list[str] = []
    if observation.outcome != "FAIL":
        reasons.append(f"outcome is {observation.outcome}, not FAIL")
    if (phase := junit_error_phase(observation)) is not None:
        reasons.append(phase)

    mapping = (identity_map or {}).get(observation.test_id)
    if observation.identity_kind == "pytest_node_id":
        node_id, identity_source = observation.test_id, "pytest_node_id"
    elif mapping is not None:
        node_id, identity_source = mapping.node_id, "verified_mapping"
    else:
        node_id, identity_source = None, None
        reasons.append("JUnit identity has no reviewed mapping to a pytest node ID")
    if node_id is not None and "::" not in node_id:
        reasons.append(f"identity {node_id!r} does not name a single pytest node")

    commit = observation.commit
    if commit is None:
        reasons.append("tested commit is unknown")
    elif not FULL_SHA.match(commit):
        reasons.append(f"commit {commit!r} is not a full 40-character SHA")

    failed_at, time_source, time_problem = _event_time(observation)
    if time_problem:
        reasons.append(time_problem)

    details = observation.failure_details
    raw_message = details.message if details else None
    raw_traceback = details.traceback if details else None
    message = redact(raw_message or "", repo_root=repo_root)
    traceback = redact(raw_traceback or "", repo_root=repo_root)
    error_type, first_line = parse_exception(
        message.text or None, traceback.text or None, details.type if details else None
    )
    if not error_type and not first_line:
        reasons.append("no exception type or message in the failure details")

    if reasons:
        return Blocked(
            execution_id=observation.execution_id,
            reported_identity=observation.test_id, reasons=reasons,
        )

    frames, omitted = parse_frames(traceback.text)
    signature = f"{error_type}: {first_line}" if error_type and first_line else (
        error_type or first_line
    )
    log = traceback.text or message.text
    counts: dict[str, int] = {}
    for part in (message.counts, traceback.counts):
        for kind, number in part.items():
            counts[kind] = counts.get(kind, 0) + number
    record = FailureRecord(
        failure_id=episode_id(observation.execution_id),
        repo=observation.repository,
        commit=commit,
        last_green_commit=None,  # needs prior passing evidence for this target
        failed_at=failed_at,
        test_id=node_id,
        error_signature=signature,
        error_type=error_type,
        stack_frames=frames,
        log_redacted=log[-LOG_LIMIT:],
        infra_signal=False,      # set only by the corroborated infrastructure rule
    )
    return Episode(
        record=record,
        execution_id=observation.execution_id,
        reported_identity=observation.test_id,
        identity_source=identity_source,
        identity_evidence=mapping.evidence if identity_source == "verified_mapping" else None,
        failed_at_source=time_source,
        provenance=observation.provenance,
        frames_omitted=omitted,
        redactions=counts,
        log_truncated=len(log) > LOG_LIMIT,
    )


def load_identity_map(path: Path) -> dict[str, IdentityMapping]:
    entries = TypeAdapter(list[IdentityMapping]).validate_json(path.read_bytes())
    mapping: dict[str, IdentityMapping] = {}
    for entry in entries:
        if mapping.setdefault(entry.identity, entry) != entry:
            raise ValueError(f"conflicting mappings for {entry.identity!r}")
    return mapping


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("observations", type=Path, help="normalized JSONL from witness.ingestion")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--identity-map", type=Path)
    parser.add_argument("--repo-root", help="local checkout path, redacted and made relative")
    args = parser.parse_args(argv)

    identity_map = load_identity_map(args.identity_map) if args.identity_map else None
    episodes, blocked = [], []
    for line in args.observations.read_text(encoding="utf-8").splitlines():
        observation = TestExecutionRecord.model_validate_json(line)
        if observation.outcome != "FAIL" and junit_error_phase(observation) is None:
            continue  # passes and skips are history, not episodes
        # JUnit <error> and unrecognized-status rows are UNKNOWN, so extract always
        # blocks them: they are counted in blocked.jsonl instead of vanishing.
        result = extract(observation, identity_map=identity_map, repo_root=args.repo_root)
        (episodes if isinstance(result, Episode) else blocked).append(result)

    args.output.mkdir(parents=True, exist_ok=True)
    for name, rows in (("episodes.jsonl", episodes), ("blocked.jsonl", blocked)):
        (args.output / name).write_text(
            "".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8"
        )
    print(json.dumps({"episodes": len(episodes), "blocked": len(blocked),
                      "output": str(args.output)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
