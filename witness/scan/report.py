"""Write the scan summary. STUB: no logic yet."""

from __future__ import annotations

from pathlib import Path

from witness.scan.models import ScanResult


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
    raise NotImplementedError("write_summary is a Wave 0 stub")
