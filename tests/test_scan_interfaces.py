"""Risk: the shared scan interfaces drift or stop importing while three
sessions build on them in parallel.

Pure contract check: imports, signatures, dataclass fields and frozenness.
It never calls prepare_target, run_tests or write_summary; their behaviour
is covered by tests/test_scan_target.py and tests/test_scan_report.py."""

import dataclasses
import inspect
from pathlib import Path

import pytest

from witness.scan import ScanError, ScanResult, Target
from witness.scan import models, report, target


def test_scan_exports_are_the_model_types():
    assert issubclass(ScanError, Exception)
    assert models.Target is Target and models.ScanResult is ScanResult


def test_scan_dataclass_fields_are_fixed():
    assert [f.name for f in dataclasses.fields(Target)] == [
        "repo", "ref_sha", "last_good_sha", "repo_dir", "python", "install_log"]
    assert [f.name for f in dataclasses.fields(ScanResult)] == [
        "test_id", "verdict", "action", "reason", "axis_counts", "run_dir", "error"]


def test_scan_dataclasses_are_frozen(tmp_path: Path):
    assert Target.__dataclass_params__.frozen
    assert ScanResult.__dataclass_params__.frozen
    t = Target("MOCK/repo", "a" * 40, None, tmp_path, tmp_path, tmp_path / "log")
    with pytest.raises(dataclasses.FrozenInstanceError):
        t.repo = "x"  # type: ignore[misc]


def test_scan_function_signatures_are_fixed():
    assert list(inspect.signature(target.prepare_target).parameters) == [
        "repo", "ref", "out_dir", "install_cmd", "last_good"]
    assert list(inspect.signature(target.run_tests).parameters) == [
        "target", "out_dir", "tests"]
    summary = inspect.signature(report.write_summary).parameters
    assert list(summary) == ["results", "out_dir", "repo", "ref", "last_good", "run_info"]
    # run_info was added for SIE scans: optional and keyword-only, so callers
    # written against the original five parameters are unaffected.
    assert summary["run_info"].kind is inspect.Parameter.KEYWORD_ONLY
    assert summary["run_info"].default is None
