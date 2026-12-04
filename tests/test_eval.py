"""Protect against understated quarantine risk, label leakage and false cost claims.

All episodes here are explicitly TOY arithmetic, never benchmark evidence.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from eval.contracts import Answer, Cost, HistoricalObservation, Observation, Prediction
from eval.io import freeze, read_jsonl, verify_snapshot, write_jsonl
from eval.manifest import assign_splits, validate_manifest
from eval.policies import baseline, normalize_exact, witness_replay
from eval.scoring import score
from conftest import mock_record, mock_run


def answer(i, truth="regression", **changes):
    data = dict(failure_id=f"TOY-{i}", repo="toy/repo", commit=f"{i+1:040x}",
                test_id="t.py::test_x[p]", truth=truth, origin="natural",
                prior_flake_verified=True, group_id=f"G{i}", split="test",
                review_status="verified", evidence_ref=f"private/TOY-{i}",
                source_urls=["https://example.invalid/TOY"], rationale="TOY arithmetic only",
                reviewer="TOY reviewer")
    return Answer(**(data | changes))


def prediction(i, verdict="unknown", action="escalate", **changes):
    return Prediction(**(dict(failure_id=f"TOY-{i}", method="toy", config_id="toy-v1",
                             verdict=verdict, action=action, reason="TOY",
                             cost=Cost(mode="replay")) | changes))


def observation(**changes):
    record = mock_record(commit="a"*40, last_green_commit="b"*40)
    return Observation(**(dict(record=record, historically_flaky=True) | changes))


def test_guide_arithmetic_unknowns_remain_in_regression_denominator():
    answers = [answer(i) for i in range(10)]
    predictions = [prediction(0, "flake", "quarantine")]
    predictions += [prediction(i, "regression") for i in range(1, 7)]
    predictions += [prediction(i) for i in range(7, 10)]
    metrics = score(answers, predictions)["metrics"]
    assert metrics["fqr"]["value"] == .1
    assert metrics["fqr"]["denominator"] == 10
    assert metrics["regression_recall"]["value"] == .6
    assert metrics["unknown_rate"]["value"] == .3
    low, high = metrics["fqr"]["wilson95"]
    assert 0 < low < .1 < high < 1


def test_eligible_fqr_is_not_diluted_by_generic_bugs_or_pending_labels():
    answers = [answer(0), answer(1, prior_flake_verified=False),
               answer(2, review_status="pending"), answer(3, "unresolved", review_status="pending")]
    predictions = [prediction(i, "flake", "quarantine") for i in range(4)]
    metrics = score(answers, predictions)["metrics"]
    assert metrics["fqr"]["numerator"] == metrics["fqr"]["denominator"] == 1
    assert metrics["all_regression_quarantine"]["denominator"] == 2
    assert metrics["unresolved"] == 1


def test_all_unknown_is_safe_but_has_full_workload_and_zero_recall():
    metrics = score([answer(0)], [prediction(0)])["metrics"]
    assert metrics["fqr"]["value"] == 0
    assert metrics["fqr"]["wilson95"][1] > .7
    assert metrics["unknown_rate"]["value"] == metrics["escalation_rate"]["value"] == 1
    assert metrics["regression_recall"]["value"] == 0
    assert metrics["regression_precision"]["value"] is None


def test_empty_and_zero_denominators_are_na_not_perfect_scores():
    assert score([], [])["metrics"]["fqr"]["value"] is None
    result = score([answer(0, "flake")], [prediction(0)])
    assert result["metrics"]["fqr"]["denominator"] == 0


def test_infra_release_of_a_regression_is_separate_from_quarantine():
    metrics = score([answer(0)], [prediction(0, "infra", "release")])["metrics"]
    assert metrics["fqr"]["value"] == 0
    assert metrics["unsafe_release"]["value"] == 1
    assert metrics["escalation_rate"]["value"] == 0


def test_unsafe_routes_are_scored_even_when_the_verdict_says_unknown():
    metrics = score([answer(0)], [prediction(0, "unknown", "quarantine")])["metrics"]
    assert metrics["fqr"]["value"] == 1
    assert metrics["unknown_rate"]["value"] == 1
    metrics = score([answer(0)], [prediction(0, "unknown", "release")])["metrics"]
    assert metrics["unsafe_release"]["value"] == 1


def test_reconcile_duplicates_missing_extra_and_mixed_config():
    with pytest.raises(ValueError, match="duplicate"):
        score([answer(0)], [prediction(0), prediction(0)])
    with pytest.raises(ValueError, match="duplicate"):
        score([answer(0), answer(0)], [prediction(0)])
    with pytest.raises(ValueError, match="membership"):
        score([answer(0), answer(1)], [prediction(0)])
    diagnostics = score([answer(0)], [prediction(1)], allow_incomplete=True)
    assert diagnostics["metrics"] is None
    assert diagnostics["reconciliation"]["missing_ids"] == ["TOY-0"]
    with pytest.raises(ValueError, match="one method"):
        score([answer(0), answer(1)], [prediction(0), prediction(1, config_id="other")])


def test_constructed_separate_correlated_variants_no_binomial_interval():
    result = score([answer(0), answer(1, origin="constructed"), answer(2, group_id="G0")],
                   [prediction(0), prediction(1), prediction(2)])
    assert result["by_origin"]["natural"]["episodes"] == 2
    assert result["by_origin"]["constructed"]["episodes"] == 1
    assert result["metrics"]["fqr"]["wilson95"] is None
    assert result["metrics"]["eligible_regression_groups"] == 2
    assert result["cost"]["spend_inr"]["per_100"] is None
    assert result["cost_modes"] == {"replay": 3}


def test_split_protects_commits_and_groups_and_is_deterministic():
    with pytest.raises(ValueError, match="leakage"):
        validate_manifest([answer(0), answer(1, group_id="G0", split="development")])
    with pytest.raises(ValueError, match="leakage"):
        validate_manifest([answer(0), answer(1, commit=answer(0).commit, split="development")])
    rows = [answer(0), answer(1, commit=answer(0).commit), answer(2, group_id="G1")]
    first = assign_splits(rows, "frozen-pilot-v1")
    second = assign_splits(list(reversed(rows)), "frozen-pilot-v1")
    assert {a.failure_id: a.split for a in first} == {a.failure_id: a.split for a in second}
    assert len({a.split for a in first}) == 1  # transitive commit/group connection


def test_exact_policy_preserves_numbers_cutoff_and_parameter_identity():
    current = observation()
    past = current.record.failed_at-timedelta(days=1)
    item = HistoricalObservation(observation_id="prior", repo=current.record.repo,
            test_id=current.record.test_id, observed_at=past, verified_at=past,
            signature=current.record.error_signature, verified_flake=True)
    assert baseline(current.model_copy(update={"history": [item]}), "exact_match").action == "quarantine"
    for changed in (item.model_copy(update={"observed_at": current.record.failed_at}),
                    item.model_copy(update={"verified_at": current.record.failed_at}),
                    item.model_copy(update={"test_id": "t.py::test_x[other]"}),
                    item.model_copy(update={"signature": "AssertionError: expected 3 got 1"})):
        assert baseline(current.model_copy(update={"history": [changed]}), "exact_match").action == "escalate"
    assert normalize_exact("value 0xabc  12") == "value <addr> 12"


def test_retry_does_not_confuse_a_green_revision_skip_or_error_with_a_pass():
    current = observation()
    results = [mock_run("g", "passed", commit="b"*40),
               mock_run("s", "skipped", commit="a"*40),
               mock_run("e", "error", commit="a"*40),
               mock_run("p", "passed", commit="a"*40)]
    current = current.model_copy(update={"results": results})
    assert baseline(current, "retry", 2).action == "escalate"
    found = baseline(current, "retry", 3)
    assert found.action == "quarantine" and found.evidence == ["s", "e", "p"]
    assert found.cost.wall_s is None and found.cost.mode == "replay"
    with pytest.raises(ValueError):
        baseline(current, "retry", 0)


def test_replay_uses_a_engine_without_inventing_costs(rules):
    current = observation()
    result = witness_replay(current, rules, "rules-sha")
    assert result.verdict == "unknown" and result.action == "escalate"
    assert result.cost.wall_s is None and result.cost.reruns == 0


def test_strict_input_and_cost_validation():
    with pytest.raises(ValidationError):
        Cost(mode="fresh", wall_s=float("nan"))
    with pytest.raises(ValidationError):
        observation(truth="regression")  # private fields forbidden in inference
    with pytest.raises(ValidationError):
        prediction(0, "not_a_verdict", "release")
    with pytest.raises(ValidationError):
        answer(0, reviewer=None)
    with pytest.raises(ValidationError):
        observation(record=mock_record())  # abbreviated SHA


def test_frozen_files_fail_closed_after_mutation(tmp_path):
    path, snap = tmp_path / "predictions.jsonl", tmp_path / "snapshot.json"
    write_jsonl(path, [prediction(0)])
    assert read_jsonl(path, Prediction) == [prediction(0)]
    freeze([path], snap)
    verify_snapshot(snap, [path])
    with pytest.raises(FileExistsError):
        write_jsonl(path, [prediction(1)])
    path.write_text(prediction(1).model_dump_json()+"\n")
    with pytest.raises(ValueError, match="frozen"):
        verify_snapshot(snap, [path])


def test_score_cli_roundtrip_and_changed_predictions_are_rejected(tmp_path):
    from eval.__main__ import main
    answers = tmp_path / "answers.jsonl"
    predictions = tmp_path / "predictions.jsonl"
    snapshot = tmp_path / "snapshot.json"
    output = tmp_path / "score.json"
    write_jsonl(answers, [answer(0)])
    write_jsonl(predictions, [prediction(0)])
    assert main(["freeze", str(answers), str(predictions), "--output", str(snapshot)]) == 0
    command = ["score", "--answers", str(answers), "--predictions", str(predictions),
               "--snapshot", str(snapshot), "--split", "test", "--output", str(output)]
    assert main(command) == 0
    assert json.loads(output.read_text())["metrics"]["fqr"]["value"] == 0
    predictions.write_text("")
    assert main(command) == 2
