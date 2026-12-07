"""Data types shared by the `witness scan` modules.

These are plain frozen dataclasses, not shared schemas: they never cross into
Person A's code. Anything a verdict needs still travels in the existing schemas.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class ScanError(Exception):
    """A scan step could not go on (clone, checkout, install or test run failed).

    The message says which step failed and where its log is, if there is one.
    """


@dataclass(frozen=True)
class Target:
    """One repo checked out at one commit, with an environment to run it in.

    repo: the repo as given by the user (URL or local path), kept for reports.
    ref_sha: full commit sha the user's ref resolved to; tests run here.
    last_good_sha: full sha of a known good commit, or None if not given.
        Only history strictly earlier than ref_sha may be used for retrieval.
    repo_dir: the checked-out working tree.
    python: interpreter of the environment the repo was installed into.
    install_log: log of the install step (stdout and stderr).
    """

    repo: str
    ref_sha: str
    last_good_sha: str | None
    repo_dir: Path
    python: Path
    install_log: Path


@dataclass(frozen=True)
class ScanResult:
    """The outcome of triaging one failing test.

    test_id: exact test id as it appears in the JUnit XML.
    verdict, action, reason: copied from the verdict issued by witness/verdict.py;
        None when no verdict was reached (see error). Scan code never invents them.
    axis_counts: per-axis tallies, axis name -> {value: count}. Empty when none.
    run_dir: directory holding this test's run artifacts, or None if not created.
    error: why this test could not be triaged, or None on success.
        Exactly one of verdict and error is expected to be set.
    """

    test_id: str
    verdict: str | None
    action: str | None
    reason: str | None
    axis_counts: dict[str, dict[str, int]]
    run_dir: Path | None
    error: str | None
