"""MOCK scan output: preserve engine facts and keep reports safe to share."""

import getpass
import json
import socket
from pathlib import Path

import pytest

from witness.scan.models import ScanResult
from witness.scan.report import write_summary


def result(**changes):
    return ScanResult(**(dict(test_id="MOCK/test.py::test_one", verdict="unknown", action="escalate",
        reason="MOCK symptom not reproduced", axis_counts={}, run_dir=None, error=None) | changes))


def load(rows, out, last_good="a" * 40, **kwargs):
    md, data = write_summary(rows, out, repo="MOCK/repo", ref="b" * 40, last_good=last_good, **kwargs)
    return md.read_text(encoding="utf-8"), json.loads(data.read_text(encoding="utf-8"))


@pytest.mark.parametrize(("verdict", "action"), [
    ("flake", "quarantine_pr"), ("regression", "attribute"), ("infra", "escalate"), ("unknown", "escalate")])
def test_verdicts_are_copied_not_reclassified(tmp_path, verdict, action):
    counts = {"repeat": {"passed": 2, "failed": 1, "error": 0}, "environment": {"error": 3}}
    md, data = load([result(verdict=verdict, action=action, axis_counts=counts)], tmp_path)
    row = data["results"][0]
    assert (row["verdict"], row["action"], row["axis_counts"]) == (verdict, action, counts)
    assert "passed: 2" in md and "failed: 1" in md and "error: 0" in md
    assert "environment (error: 3)" in md


def test_errors_and_missing_measurements_are_explicit(tmp_path):
    rows = [result(), result(test_id="MOCK/install", verdict=None, action=None, reason=None,
                             error="MOCK installation failed", axis_counts={"repeat": {"failed": None}})]
    md, data = load(rows, tmp_path, last_good=None)
    assert "none: flake cannot be concluded without a last good commit (D47)" in md
    assert data["last_good"] is None
    assert data["results"][0]["axis_counts"] == {}
    assert data["results"][1]["verdict"] is None
    assert data["results"][1]["axis_counts"]["repeat"]["failed"] is None
    assert "not measured" in md and "MOCK installation failed" in md.split("## Errors")[1]


def test_run_folders_are_relative_text_not_links(tmp_path):
    run = tmp_path / "runs" / "MOCK [run] #1"
    run.mkdir(parents=True)
    md, data = load([result(run_dir=run), result(run_dir=Path("runs/MOCK-relative"))], tmp_path)
    assert data["results"][0]["run_dir"] == "runs/MOCK [run] #1"
    assert r"| runs/MOCK \[run\] #1 |" in md
    assert "](" not in md  # a relative link is a 404 on a GitHub run page
    assert "under Artifacts" in md
    assert data["results"][1]["run_dir"] == "runs/MOCK-relative"
    assert str(tmp_path) not in md


@pytest.mark.parametrize("folder", ["../MOCK-outside", r"C:\Users\MOCK Alice\private", "/opt/MOCK-private"])
def test_outside_run_paths_are_never_exported(tmp_path, folder):
    md, data = load([result(run_dir=Path(folder))], tmp_path)
    assert data["results"][0]["run_dir"] is None
    assert "MOCK-outside" not in md and "MOCK Alice" not in md and "MOCK-private" not in md


def test_symlink_escape_is_not_linked(tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-MOCK-external")
    outside.mkdir()
    link = tmp_path / "MOCK-link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks requires OS privileges")
    _, data = load([result(run_dir=link)], tmp_path)
    assert data["results"][0]["run_dir"] is None


def test_paths_and_local_identity_are_scrubbed_in_every_text_field(tmp_path):
    private = (r' C:\Users\MOCK Alice\repo\test.py | D:\private\failure.log | '
               r' \\MOCK-HOST\share\private.log | /home/MOCK Bob/repo/test.py | /tmp/MOCK-log | /opt/MOCK-log ')
    private += f"{getpass.getuser()} {socket.gethostname()}"
    row = result(test_id=private, verdict=None, action=private, reason=private, error=private,
                 axis_counts={private: {private: 0}})
    md, data_file = write_summary([row], tmp_path, repo=private, ref=private, last_good=private)
    for text in (md.read_text(encoding="utf-8"), data_file.read_text(encoding="utf-8")):
        for secret in ("MOCK Alice", "MOCK Bob", "MOCK-HOST", "D:\\private", "/tmp/MOCK-log", "/opt/MOCK-log"):
            assert secret not in text
        assert getpass.getuser().lower() not in text.lower()
        assert socket.gethostname().lower() not in text.lower()


def test_public_repository_url_survives_and_markdown_cannot_inject_rows(tmp_path):
    evil = 'MOCK | <script>\n[click](https://MOCK.invalid) `code`'
    md, data = write_summary([result(test_id=evil, reason=evil)], tmp_path,
        repo="https://github.com/MOCK/repo", ref="MOCK-ref", last_good=None)
    text = md.read_text(encoding="utf-8")
    assert "https://github.com/MOCK/repo" in text
    assert "<script>" not in text and "[click](" not in text
    assert "\\|" in text and "<br>" in text
    assert json.loads(data.read_text())["results"][0]["reason"] == evil


@pytest.mark.parametrize("changes", [dict(verdict=None), dict(error="MOCK error"),
    dict(verdict="MOCK invented"), dict(axis_counts={"repeat": {"failed": -1}}),
    dict(axis_counts={"repeat": {"failed": True}})])
def test_invalid_input_never_creates_a_report(tmp_path, changes):
    with pytest.raises(ValueError):
        load([result(**changes)], tmp_path / "not-created")
    assert not (tmp_path / "not-created").exists()


def test_empty_report_is_not_a_claim_of_green_tests_and_is_deterministic(tmp_path):
    md, data = load([], tmp_path)
    assert data["results"] == [] and "does not establish that the test suite passed" in md
    before = (tmp_path / "summary.json").read_bytes()
    load([], tmp_path)
    assert before == (tmp_path / "summary.json").read_bytes()
