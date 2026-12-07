"""Risk: the Wave 0 scan interfaces drift or stop importing while three
sessions build on them in parallel."""

import dataclasses
import inspect
from pathlib import Path

import pytest

from witness.scan import ScanError, ScanResult, Target
from witness.scan import models, report, target


def test_scan_interfaces_import_and_are_stubs(tmp_path: Path):
    assert issubclass(ScanError, Exception)
    assert models.Target is Target and models.ScanResult is ScanResult
    assert [f.name for f in dataclasses.fields(Target)] == [
        "repo", "ref_sha", "last_good_sha", "repo_dir", "python", "install_log"]
    assert [f.name for f in dataclasses.fields(ScanResult)] == [
        "test_id", "verdict", "action", "reason", "axis_counts", "run_dir", "error"]

    t = Target("r", "a" * 40, None, tmp_path, tmp_path, tmp_path / "log")
    with pytest.raises(dataclasses.FrozenInstanceError):
        t.repo = "x"  # type: ignore[misc]

    assert list(inspect.signature(target.prepare_target).parameters) == [
        "repo", "ref", "out_dir", "install_cmd", "last_good"]
    assert list(inspect.signature(target.run_tests).parameters) == [
        "target", "out_dir", "tests"]
    assert list(inspect.signature(report.write_summary).parameters) == [
        "results", "out_dir", "repo", "ref", "last_good"]

    with pytest.raises(NotImplementedError):
        target.prepare_target("r", "main", tmp_path)
    with pytest.raises(NotImplementedError):
        target.run_tests(t, tmp_path)
    # Reporting is implemented; the shared signature and output pair stay fixed.
    md, summary = report.write_summary([], tmp_path, repo="MOCK/repo", ref="main", last_good=None)
    assert md.is_file() and summary.is_file()
