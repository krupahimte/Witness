import json

import pytest

from conftest import mock_record, mock_run
from eval.collect import load_run
from eval.collect_person_a import collect, load_agent


def fixture_agent(tmp_path):
    folder = tmp_path/"agent"
    folder.mkdir()
    record = mock_record(commit="a"*40, last_green_commit="b"*40)
    run = mock_run("TOY-run", "passed", commit=record.commit)
    verdict = dict(failure_id=record.failure_id, verdict="unknown", action="escalate",
                   pass_count=1, fail_count=0, evidence=[], missing_evidence="TOY not reproduced", suspects=None)
    report = dict(failure_id=record.failure_id, test_id=record.test_id, route="investigated",
        verdict=verdict, order_source="rules", explanation_source="code", outcome="escalation", summary="TOY")
    recipe = dict(failure_id=record.failure_id, test_id=record.test_id, commit=record.commit,
                  last_green_commit=record.last_green_commit, verdict=verdict)
    for name, value in (("agent_report", report), ("recipe", recipe), ("investigation", {"run_ids": [run.run_id]})):
        (folder/f"{name}.json").write_text(json.dumps(value))
    (folder/"run_results.jsonl").write_text(run.model_dump_json()+"\n")
    file = tmp_path/"record.json"
    file.write_text(record.model_dump_json())
    return folder, file


def test_person_a_format_is_separate_and_native_report_is_preserved(tmp_path):
    folder, file = fixture_agent(tmp_path)
    with pytest.raises(ValueError, match="Person A agent format"):
        load_run(folder)
    result = collect([folder], [file], tmp_path/"collection", "c"*40, "TOY-A-v1")
    assert result["native_format"] == "person-a-agent"
    assert (tmp_path/"collection/run-001/agent_report.json").read_bytes() == (folder/"agent_report.json").read_bytes()


def test_person_a_rejects_unmeasured_models_and_changed_green_identity(tmp_path):
    folder, file = fixture_agent(tmp_path)
    path = folder/"agent_report.json"
    report = json.loads(path.read_text())
    report["order_source"] = "llm"
    path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="model accounting"):
        load_agent(folder, file, "TOY")
    report["order_source"] = "rules"
    path.write_text(json.dumps(report))
    path = folder/"recipe.json"
    recipe = json.loads(path.read_text())
    recipe["last_green_commit"] = "d"*40
    path.write_text(json.dumps(recipe))
    with pytest.raises(ValueError, match="identity/control"):
        load_agent(folder, file, "TOY")
