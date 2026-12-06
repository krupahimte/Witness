"""Protect the native-to-evaluation seam and avoid counting replay twice."""

import json

import pytest

from eval.collect import collect, compare_replay, load_run
from eval.contracts import Cost, Prediction
from conftest import mock_record


def fixture_run(tmp_path, name="run", **changes):
    folder = tmp_path/name
    folder.mkdir()
    record = mock_record(commit="a"*40, last_green_commit="b"*40)
    prediction = Prediction(failure_id=record.failure_id, method="TOY-method", config_id="TOY-v1",
        verdict="unknown", action="escalate", reason="TOY no evidence",
        cost=Cost(mode="policy_only", reruns=0, model_calls=0))
    triage = dict(record=record.model_dump(mode="json"), failure_id=record.failure_id,
        verdict=dict(failure_id=record.failure_id, verdict="unknown", action="escalate",
                     pass_count=0, fail_count=0, missing_evidence="TOY no evidence"),
        method=prediction.method, config_id=prediction.config_id, run_ids=[], model_calls=[],
        axis_order=[], stop_reason=None, errors=[], versions={})
    triage.update(changes)
    (folder/"prediction.json").write_text(prediction.model_dump_json())
    (folder/"triage.json").write_text(json.dumps(triage))
    return folder, prediction


def test_collect_preserves_native_json_and_rejects_duplicate_or_missing_cohort(tmp_path):
    folder, prediction = fixture_run(tmp_path)
    out = tmp_path/"collection"
    result = collect([folder], out, "c"*40, {prediction.failure_id})
    assert result["count"] == 1
    assert (out/"run-001/prediction.json").read_bytes() == (folder/"prediction.json").read_bytes()
    with pytest.raises(ValueError, match="duplicate"):
        collect([folder, folder], tmp_path/"duplicate", "c"*40)
    with pytest.raises(ValueError, match="cohort"):
        collect([folder], tmp_path/"missing", "c"*40, {"other"})


@pytest.mark.parametrize("change,reason", [
    ({"failure_id": "other"}, "identity"),
    ({"run_ids": ["missing"]}, "evidence"),
    ({"model_calls": [{"cached": False}]}, "call count"),
    ({"method": "other"}, "method/config"),
])
def test_native_artifacts_must_reconcile(tmp_path, change, reason):
    folder, _ = fixture_run(tmp_path, **change)
    with pytest.raises(ValueError, match=reason):
        load_run(folder)


def test_replay_equivalence_compares_decisions_not_elapsed_time(tmp_path):
    _, prediction = fixture_run(tmp_path)
    fresh = prediction.model_copy(update={"cost": Cost(mode="fresh", reruns=2, wall_s=5.)})
    replay = prediction.model_copy(update={"cost": Cost(mode="replay", reruns=2, wall_s=.1)})
    assert compare_replay(fresh, replay)["identical_decision"]
    changed = replay.model_copy(update={"action": "release"})
    assert not compare_replay(fresh, changed)["identical_decision"]
