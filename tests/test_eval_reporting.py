"""A plot must not hide toy status, incomplete cohorts or natural/constructed origin."""

import json

import pytest

from eval.reporting import write_report
from eval.scoring import score
from test_eval import answer, prediction


def test_report_labels_toy_automatically_and_writes_origin_counts(tmp_path):
    report = score([answer(0)], [prediction(0)])
    output = tmp_path / "report"
    write_report([report], output)
    assert "TOY" in (output / "limitations.txt").read_text()
    assert "natural" in (output / "by-origin.csv").read_text()
    assert "constructed" in (output / "by-origin.csv").read_text()
    assert (output / "comparison.csv").is_file()
    # Optional charts are verified when the rendering extra is installed.
    try:
        import matplotlib
    except ImportError:
        assert (output / "charts-unavailable.txt").exists()
    else:
        assert (output / "risk-versus-escalation.png").stat().st_size > 1000
        assert (output / "confusion-01.png").stat().st_size > 1000
    with pytest.raises(FileExistsError):
        write_report([report], output)


def test_toy_cannot_be_mixed_into_real_metrics():
    real = answer(1, failure_id="E001", repo="public/project")
    with pytest.raises(ValueError, match="toy/mock"):
        score([answer(0), real], [prediction(0), prediction(1, failure_id="E001")])


def test_cli_rejects_comparing_different_frozen_cohorts(tmp_path):
    from eval.__main__ import main
    files = []
    for i in range(2):
        report = score([answer(0)], [prediction(0, method=f"method{i}")])
        report.update(provenance={"answers_sha256": f"different-{i}"}, split="test")
        file = tmp_path / f"score-{i}.json"
        file.write_text(json.dumps(report))
        files.append(str(file))
    assert main(["report", *files, "--output", str(tmp_path / "report")]) == 2
