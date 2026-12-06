import json

import pytest

from eval.collect import load_run
from test_eval_collection import fixture_run


def test_b_collection_accepts_a_act_report_in_the_same_folder(tmp_path):
    folder, expected = fixture_run(tmp_path)
    triage = json.loads((folder/"triage.json").read_text())
    (folder/"agent_report.json").write_text(json.dumps(dict(
        failure_id=expected.failure_id, verdict=triage["verdict"])))
    actual, _ = load_run(folder)
    assert actual == expected


def test_combined_a_b_reports_cannot_disagree_silently(tmp_path):
    folder, _ = fixture_run(tmp_path)
    triage = json.loads((folder/"triage.json").read_text())
    (folder/"agent_report.json").write_text(json.dumps(dict(
        failure_id="different-episode", verdict=triage["verdict"])))
    with pytest.raises(ValueError, match="combined A/B"):
        load_run(folder)
