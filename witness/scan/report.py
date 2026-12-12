"""Export scan outcomes without reclassifying failures or exposing local paths."""

from __future__ import annotations

import getpass
import html
import json
import re
import socket
from pathlib import Path, PureWindowsPath

from witness.scan.models import ScanResult


def _scrub(text: str) -> str:
    # Home names may contain spaces, including in captures from other machines.
    text = re.sub(r"(?i)\b[a-z]:(\\{1,2}|/)Users\1[^\\/\r\n\"'<>|]+", "[home]", text)
    text = re.sub(r"(?<![\w:/])/(?:home|Users)/[^/\r\n\"'<>|]+", "[home]", text)
    # Drive/UNC paths and absolute POSIX paths. Public https URLs remain intact.
    text = re.sub(r"(?i)\b[a-z]:[\\/](?:[^\\/\r\n\"'<>|]*[\\/])*[^\s\"'<>|,;)]*", "[path]", text)
    text = re.sub(r"\\\\[^\\\s]+\\[^\r\n\"'<>|]*", "[path]", text)
    text = re.sub(r"(?<![\w:/])/(?!/)[^\s\"'<>|,;)\]}]+", "[path]", text)
    # The generic path rules also cover other machines; these cover local prose.
    for word in sorted({getpass.getuser(), Path.home().name, socket.gethostname()}, key=len, reverse=True):
        if len(word) >= 3:
            text = re.sub(re.escape(word), "[private]", text, flags=re.IGNORECASE)
    return text


def _relative_run(run_dir: Path | None, out_dir: Path) -> str | None:
    if run_dir is None:
        return None
    run_dir = Path(run_dir)
    # A foreign drive path must not become a relative path on POSIX.
    if PureWindowsPath(str(run_dir)).is_absolute() and not run_dir.is_absolute():
        return None
    candidate = run_dir if run_dir.is_absolute() else out_dir / run_dir
    try:
        relative = candidate.resolve().relative_to(out_dir.resolve()).as_posix()
    except ValueError:
        return None  # includes parent traversal and symlinks outside the report
    safe = _scrub(relative)
    return relative if safe == relative else None


def _cell(value: str | None) -> str:
    if value is None:
        return "not measured"
    text = html.escape(value, quote=False).replace("\r\n", "\n").replace("\r", "\n")
    for char in "\\|`*_[]()":
        text = text.replace(char, "\\" + char)
    return text.replace("\n", "<br>")


def _axis_text(counts: dict) -> str:
    if not counts:
        return "not measured"
    pieces = []
    for axis, outcomes in sorted(counts.items()):
        detail = ", ".join(f"{_cell(str(outcome))}: {count if count is not None else 'not measured'}"
                           for outcome, count in sorted(outcomes.items()))
        pieces.append(f"{_cell(axis)} ({detail or 'not measured'})")
    return " · ".join(pieces)


def write_summary(
    results: list[ScanResult],
    out_dir: Path,
    *,
    repo: str,
    ref: str,
    last_good: str | None,
) -> tuple[Path, Path]:
    """Write summary.md and summary.json for one scan into `out_dir`.

    results: one ScanResult per failing test, in any order.
    repo, ref, last_good: what was scanned, as recorded in the Target.

    Both files hold the same facts: every result with its test id, verdict,
    action, reason, axis counts, run dir and error. Results with an error are
    listed as not triaged, never given a verdict. Values that were not measured
    are written as null (json) or "not measured" (md), never as 0.
    Returns (summary_md_path, summary_json_path).
    """
    rows = []
    for result in results:
        if (result.verdict is None) == (result.error is None):
            raise ValueError("each scan result needs exactly one of verdict and error")
        if result.verdict is not None and result.verdict not in {"flake", "regression", "infra", "unknown"}:
            raise ValueError("unrecognized scan verdict")
        counts = {}
        for axis, outcomes in result.axis_counts.items():
            counts[_scrub(axis)] = {}
            for outcome, count in outcomes.items():
                if count is not None and (type(count) is not int or count < 0):
                    raise ValueError("axis counts must be nonnegative integers or None")
                counts[_scrub(axis)][_scrub(outcome)] = count
        rows.append({
            "test_id": _scrub(result.test_id), "verdict": result.verdict,
            "action": _scrub(result.action) if result.action is not None else None,
            "reason": _scrub(result.reason) if result.reason is not None else None,
            "axis_counts": counts, "run_dir": _relative_run(result.run_dir, Path(out_dir)),
            "error": _scrub(result.error) if result.error is not None else None,
        })
    payload = {"schema_version": 1, "repo": _scrub(repo), "ref": _scrub(ref),
               "last_good": _scrub(last_good) if last_good is not None else None, "results": rows}
    good = (_cell(payload["last_good"]) if last_good is not None else
            "none: flake cannot be concluded without a last good commit (D47)")
    lines = ["# Witness scan summary", "", f"Repository: {_cell(payload['repo'])}",
             f"Ref: {_cell(payload['ref'])}", f"Last good commit: {good}", "",
             "| Test ID | Verdict | Action | Reason | Reruns per axis | Run folder |",
             "| --- | --- | --- | --- | --- | --- |"]
    for row in rows:
        # Plain text, not a link: on a GitHub run page a relative link is a 404.
        lines.append("| " + " | ".join([
            _cell(row["test_id"]), _cell(row["verdict"]), _cell(row["action"]),
            _cell(row["reason"]), _axis_text(row["axis_counts"]), _cell(row["run_dir"]),
        ]) + " |")
    if any(row["run_dir"] is not None for row in rows):
        lines += ["", "Run folders are inside this scan's output folder. On GitHub, download "
                  "the witness-scan file under Artifacts on this page and unzip it."]
    if not rows:
        lines += ["", "No failing tests were supplied. This does not establish that the test suite passed."]
    lines += ["", "## Errors", ""]
    errors = [row for row in rows if row["error"] is not None]
    lines += ([f"- {_cell(row['test_id'])}: {_cell(row['error'])}" for row in errors]
              if errors else ["None reported."])
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path, json_path = out_dir / "summary.md", out_dir / "summary.json"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                         encoding="utf-8", newline="\n")
    return md_path, json_path
