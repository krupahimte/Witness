"""Prepare a scan target and run its tests. STUB: no logic yet."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from witness.scan.models import Target


def prepare_target(
    repo: str,
    ref: str,
    out_dir: Path,
    *,
    install_cmd: Sequence[str] | None = None,
    last_good: str | None = None,
) -> Target:
    """Check out `repo` at `ref` under `out_dir` and install it in a fresh environment.

    repo: git URL or local path of the repository.
    ref: branch, tag or sha; resolved to a full sha (Target.ref_sha).
    out_dir: directory owned by this scan; everything written goes under it.
    install_cmd: argv list run in the checkout, without a shell, to install the
        project. None means the default install: try `pip install -e .[test]`;
        if that fails, `pip install -e .` plus every requirements*.txt at the
        repo root. In both cases also install pytest, pytest-randomly and
        pytest-xdist. Every command is a subprocess argument list; shell=True
        is never used.
    last_good: optional ref of a known good commit; resolved to a full sha
        (Target.last_good_sha). It must be an ancestor of ref.

    Returns a Target whose paths all exist. Writes the install output to
    Target.install_log. Raises ScanError if cloning, resolving a ref or
    installing fails; the message names the step and the log path.
    Does not run any tests.
    """
    raise NotImplementedError("prepare_target is a Wave 0 stub")


def run_tests(
    target: Target,
    out_dir: Path,
    *,
    tests: Sequence[str] | None = None,
) -> Path:
    """Run the target's test suite once and return the path of its JUnit XML.

    target: from prepare_target.
    out_dir: directory owned by this scan; the XML is written under it.
    tests: exact test ids to run. None means the whole suite.

    Failing tests are a normal outcome and do not raise. Raises ScanError only
    when no JUnit XML was produced (the runner crashed or could not start).
    """
    raise NotImplementedError("run_tests is a Wave 0 stub")
