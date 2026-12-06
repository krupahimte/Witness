"""The append-only audit log (rule 11): runs/<ts>/audit.jsonl.

D57  One JSON line per event, only ever appended, each line forced to disk.
D58  Every entry carries its number and the hash of the entry before it, so
     an edited, deleted or reordered line is found by verify_audit. One limit:
     lines cut from the very end leave no trace in the chain itself; a
     closing entry (investigation_end, proposal or escalation) marks a
     complete log.
D59  Logged: every action the agent proposes (allowed or denied, both layers,
     the model's raw replies), every check of outgoing text, the start and end
     of an investigation, and (Steps 12-13) PRs and a person's approvals.
     Witness's own allowed harness commands are not: each run is a RunResult.
D60  Write first, then act. A decision is logged before the action may run;
     if the log cannot be written, or is already damaged, the action is denied.
D61  python -m witness.audit <run_dir> prints one readable line per event.
"""

import argparse
import dataclasses
import hashlib
import json
import os
import shlex
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import Field, JsonValue, ValidationError

from witness.guard.model_gate import (
    ActionDecision, ActionDenied, GuardDecision, GuardModel, check_action, check_text,
)
from witness.rules import AllowRule
from witness.schemas import Contract, NonEmpty

AUDIT_FILE = "audit.jsonl"
START = "0" * 64  # the "previous hash" of the first entry
Hash = str  # 64 lowercase hex characters

Kind = Literal[
    "triage_start", "plan", "investigation_start", "investigation_end", "action",
    "text", "proposal", "escalation", "pr_created", "human_approval", "attribution",
]
Actor = Literal["witness", "agent", "human"]
# The entries that end a run. A log whose last entry is not one of these may
# have lost lines from its end, which the hash chain alone cannot show (D58).
CLOSING = frozenset({"investigation_end", "proposal", "escalation", "pr_created",
                     "action"})  # a `witness.agent propose` run is one action


class AuditError(RuntimeError):
    """The log could not be written, or it is damaged."""


class AuditEntry(Contract):
    seq: int = Field(ge=1)
    time: NonEmpty  # UTC, ISO 8601
    kind: Kind
    actor: Actor
    allowed: bool | None  # None: not a decision
    summary: NonEmpty  # the line the viewer prints
    details: dict[str, JsonValue]
    prev: str = Field(pattern=r"^[0-9a-f]{64}$")
    hash: str = Field(pattern=r"^[0-9a-f]{64}$")


def entry_hash(fields: dict) -> Hash:
    """sha256 of every field except hash itself, in a fixed JSON form."""
    body = {k: v for k, v in fields.items() if k != "hash"}
    text = json.dumps(body, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _plain(value: object) -> JsonValue:
    """Dataclasses and tuples as plain JSON values."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    return json.loads(json.dumps(value))


# ---- reading and checking ------------------------------------------------------


def verify_audit(run_dir: Path) -> tuple[list[AuditEntry], list[str]]:
    """Every entry that reads cleanly, and every problem found (empty = intact)."""
    path = run_dir / AUDIT_FILE
    if not path.exists():
        return [], []
    try:
        data = path.read_bytes()
    except OSError as error:
        return [], [f"the log cannot be read: {error}"]
    *lines, rest = data.split(b"\n")
    problems: list[str] = []
    if rest:
        problems.append(f"line {len(lines) + 1}: incomplete (the write was cut off)")
    entries: list[AuditEntry] = []
    prev = START
    for number, line in enumerate(lines, start=1):
        try:
            fields = json.loads(line)
            entry = AuditEntry.model_validate(fields)
        except (ValueError, ValidationError):
            problems.append(f"line {number}: not a valid entry")
            prev = None  # nothing after this can be linked
            continue
        if entry.seq != number:
            problems.append(f"line {number}: numbered {entry.seq} (lines moved or deleted)")
        if prev is not None and entry.prev != prev:
            problems.append(f"line {number}: does not follow the line before it")
        if entry_hash(fields) != entry.hash:
            problems.append(f"line {number}: changed after it was written")
        entries.append(entry)
        prev = entry.hash
    return entries, problems


def load_audit(run_dir: Path) -> list[AuditEntry]:
    entries, problems = verify_audit(run_dir)
    if problems:
        raise AuditError(f"{run_dir / AUDIT_FILE} is damaged: " + "; ".join(problems))
    return entries


# ---- writing -------------------------------------------------------------------


class AuditLog:
    """The one writer for a run's audit.jsonl."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        self.path = run_dir / AUDIT_FILE
        self._sync()

    def _sync(self) -> None:
        """Read the chain from disk: another AuditLog in the same run (the
        investigation's) may have added entries, and a log changed by hand
        must never be added to."""
        entries = load_audit(self.run_dir)
        self.seq = len(entries)
        self.last = entries[-1].hash if entries else START

    def record(self, kind: Kind, actor: Actor, summary: str,
               details: dict[str, JsonValue], allowed: bool | None = None) -> AuditEntry:
        self._sync()
        fields = {
            "seq": self.seq + 1,
            "time": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "kind": kind, "actor": actor, "allowed": allowed,
            "summary": " ".join(summary.split()) or "-",
            "details": _plain(details), "prev": self.last,
        }
        fields["hash"] = entry_hash(fields)
        entry = AuditEntry.model_validate(fields)
        line = json.dumps(fields, ensure_ascii=True, separators=(",", ":")) + "\n"
        try:
            with self.path.open("a", encoding="utf-8", newline="\n") as file:
                file.write(line)
                file.flush()
                os.fsync(file.fileno())
        except OSError as error:
            raise AuditError(f"could not write {self.path}: {error}") from error
        self.seq, self.last = entry.seq, entry.hash
        return entry

    def record_action(self, decision: ActionDecision, purpose: str,
                      actor: Actor = "agent") -> AuditEntry:
        verdict = "ALLOWED" if decision.allowed else "DENIED"
        return self.record(
            "action", actor,f"{verdict} {shlex.join(decision.argv)} - {decision.reason}",
            {"argv": list(decision.argv), "purpose": purpose,
             "allowlist": _plain(decision.allowlist), "guard": _plain(decision.guard)},
            decision.allowed,
        )

    def record_text(self, decision: GuardDecision, purpose: str, content: str) -> AuditEntry:
        verdict = "ALLOWED" if decision.allowed else "DENIED"
        return self.record(
            "text", "agent", f"{verdict} text for: {purpose} - {decision.reason}",
            {"purpose": purpose, "content": content, "guard": _plain(decision)},
            decision.allowed,
        )


# ---- D60: write first, then act ---------------------------------------------------


def _log_failed(error: Exception) -> str:
    return f"audit log could not be written, so denied ({error})"


def audited_action(log: AuditLog | None, argv: Sequence[str], purpose: str,
                   model: GuardModel, extra_rules: Sequence[AllowRule] = (),
                   actor: Actor = "agent") -> ActionDecision:
    """Decide, then log. Allowed only if the decision is safely on disk."""
    decision = check_action(argv, purpose, model, extra_rules)
    try:
        if log is None:
            raise AuditError("no audit log")
        log.record_action(decision, purpose, actor)
    except AuditError as error:
        return dataclasses.replace(decision, allowed=False, reason=_log_failed(error))
    return decision


def require_audited_action(log: AuditLog | None, argv: Sequence[str], purpose: str,
                           model: GuardModel, extra_rules: Sequence[AllowRule] = (),
                           actor: Actor = "agent") -> ActionDecision:
    decision = audited_action(log, argv, purpose, model, extra_rules, actor)
    if not decision.allowed:
        raise ActionDenied(decision)
    return decision


def audited_text(log: AuditLog | None, purpose: str, content: str,
                 model: GuardModel) -> GuardDecision:
    decision = check_text(purpose, content, model)
    try:
        if log is None:
            raise AuditError("no audit log")
        log.record_text(decision, purpose, content)
    except AuditError as error:
        return dataclasses.replace(decision, allowed=False, reason=_log_failed(error))
    return decision


# ---- D61: the viewer ---------------------------------------------------------------


def render(entries: Sequence[AuditEntry], problems: Sequence[str]) -> str:
    marks = {True: "ALLOWED", False: "DENIED ", None: "       "}
    lines = [f"{e.seq:>4}  {e.time}  {e.actor:<7} {marks[e.allowed]}  {e.kind:<19} {e.summary}"
             for e in entries]
    if problems:
        lines += ["", "LOG IS DAMAGED:", *(f"  {p}" for p in problems)]
    else:
        ended = bool(entries) and entries[-1].kind in CLOSING
        lines += ["", f"chain intact: {len(entries)} entries"
                  + ("" if ended else " (no closing entry yet: the run may not have finished)")]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m witness.audit")
    parser.add_argument("run_dir", type=Path)
    options = parser.parse_args(argv)
    if not (options.run_dir / AUDIT_FILE).exists():
        print(f"no {AUDIT_FILE} in {options.run_dir}")
        return 1
    entries, problems = verify_audit(options.run_dir)
    print(render(entries, problems))
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
