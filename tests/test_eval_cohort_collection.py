import json

import pytest

from eval.collect import collect
from test_eval_collection import fixture_run
from test_eval_junit_cohort import observation


def native_run(tmp_path, name, identifier, execution):
    folder, _ = fixture_run(tmp_path, name, input={"execution_id": execution})
    triage_file, prediction_file = folder/"triage.json", folder/"prediction.json"
    triage, prediction = json.loads(triage_file.read_text()), json.loads(prediction_file.read_text())
    prediction["failure_id"] = identifier
    triage["failure_id"] = triage["record"]["failure_id"] = triage["verdict"]["failure_id"] = identifier
    triage_file.write_text(json.dumps(triage))
    prediction_file.write_text(json.dumps(prediction))
    return folder


def test_collector_rejects_copied_originals_even_when_b_ids_differ(tmp_path):
    folders = [native_run(tmp_path, "one", "episode-one", "original"),
               native_run(tmp_path, "two", "episode-two", "copy")]
    rows = [observation("original"), observation("copy", "copy-b.xml")]
    observations = tmp_path/"observations.jsonl"
    observations.write_text(''.join(json.dumps(r)+'\n' for r in rows))
    output = tmp_path/"rejected"
    with pytest.raises(ValueError, match="copied JUnit"):
        collect(folders, output, "c"*40, observations=observations)
    assert not output.exists()


def test_collector_preserves_separate_tests_in_one_original_run(tmp_path):
    folders = [native_run(tmp_path, "one", "episode-one", "first"),
               native_run(tmp_path, "two", "episode-two", "second")]
    rows = [observation("first"), observation("second", locator="testcase[2]")]
    observations = tmp_path/"observations.jsonl"
    observations.write_text(''.join(json.dumps(r)+'\n' for r in rows))
    result = collect(folders, tmp_path/"valid", "c"*40, observations=observations)
    assert result["count"] == 2
    assert [r["execution_id"] for r in result["runs"]] == ["first", "second"]
    assert result["runs"][0]["original_observation_provenance"]["artifact_sha256"] == "b"*64
