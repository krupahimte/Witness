"""Person B's triage workflow (witness/recipe.py) with MOCK runners and models."""

import json

import pytest
from conftest import GREEN, fake_runner, mock_record

from witness import infra, recipe, retrieval, triage_models
from witness.cli import main
from witness.sie.backend import ModelCall, ModelUnavailable, NullBackend


def flaky(setting, n):  # MOCK: fails twice, then passes
    return "failed" if n <= 2 else "passed"


def failed_before_too(n):  # MOCK: same failure on the last good commit (A's D47)
    return "failed"


def never_called(setting, attempt, commit):
    raise AssertionError("the runner must not be called")


def run(tmp_path, rules, runner, **options):
    return recipe.triage(
        mock_record(), rules=rules, runs_root=tmp_path / "runs", runner=runner,
        config_id="MOCK-config", mode="fresh", backend=NullBackend(), **options,
    )


def fire_infra(monkeypatch):
    evidence = infra.InfraEvidence(
        signal=True, rule_version="MOCK-rule", reasons=["MOCK: registry 503"])
    monkeypatch.setattr(infra, "infra_evidence", lambda record, concurrent=(): evidence)


def model_guess(monkeypatch, **fields):
    call = ModelCall(model="MOCK-model", revision=None, task="decide", items=1,
                     cached=False)
    guess = triage_models.TriageGuess(calls=[call], **fields)
    monkeypatch.setattr(triage_models, "guess",
                        lambda record, backend, models, **options: guess)


def test_infra_rule_gives_infra_with_zero_reruns(tmp_path, rules, monkeypatch):
    fire_infra(monkeypatch)
    done = run(tmp_path, rules, never_called)
    assert done.verdict.verdict == "infra" and done.record.infra_signal
    assert done.prediction.action == "escalate"
    assert done.prediction.cost.reruns == 0
    assert done.prediction.cost.mode == "policy_only"
    assert "MOCK: registry 503" in done.prediction.reason
    assert done.triage["route"] == "infra_rule"
    assert not (done.run_dir / "run_results.jsonl").exists()


def test_model_infra_suggestion_does_not_set_infra_signal(tmp_path, rules, monkeypatch):
    model_guess(monkeypatch, decide="infra", decide_conf=0.99)
    done = run(tmp_path, rules, fake_runner(flaky, failed_before_too))
    assert done.record.decide == "infra" and not done.record.infra_signal
    assert done.verdict.verdict == "flake"
    assert done.prediction.action == "quarantine"
    assert any("model suggested infra" in note for note in done.triage["notes"])
    assert done.prediction.cost.model_calls == 1


def test_unavailable_models_still_complete(tmp_path, rules, monkeypatch):
    def unavailable(*args, **kwargs):
        raise ModelUnavailable("MOCK outage")

    def crashed(*args, **kwargs):
        raise RuntimeError("MOCK bug")

    monkeypatch.setattr(triage_models, "guess", unavailable)
    monkeypatch.setattr(retrieval, "find_similar", crashed)
    done = run(tmp_path, rules, fake_runner(flaky, failed_before_too))
    assert done.verdict.verdict == "flake"
    assert done.record.decide is None and done.record.category_guess is None
    assert done.record.similar_past == [] and done.record.cluster_id is None
    assert len(done.triage["errors"]) == 2
    assert done.prediction.cost.model_calls == 0


def test_flaky_only_on_the_failing_commit_stays_unknown(tmp_path, rules):
    # MOCK: flaky on the failing commit, passes every control run on the last
    # good commit. A's D47: may be a new intermittent bug, so no quarantine.
    done = run(tmp_path, rules, fake_runner(flaky))
    assert done.verdict.verdict == "unknown" and done.prediction.action == "escalate"
    assert "may be a new intermittent bug" in done.verdict.missing_evidence
    assert done.prediction.reason == done.verdict.missing_evidence
    saved = [json.loads(line) for line in
             (done.run_dir / "run_results.jsonl").read_text(encoding="utf-8").splitlines()]
    green = [r for r in saved if r["commit"] == GREEN]
    assert len(green) == rules.flake_control_runs
    assert all(r["outcome"] == "passed" for r in green)


def test_null_backend_takes_conservative_route(tmp_path, rules):
    done = run(tmp_path, rules, fake_runner(lambda s, n: "passed"))
    assert done.triage["route"] == "investigate"
    assert done.verdict.verdict == "unknown" and done.prediction.action == "escalate"
    assert done.prediction.reason == done.verdict.missing_evidence
    assert done.prediction.cost.reruns == len(done.triage["run_ids"]) > 0
    assert done.prediction.cost.spend_inr == 0.0


def test_existing_quarantine_is_investigated_by_default(tmp_path, rules, monkeypatch):
    model_guess(monkeypatch, decide="existing_quarantine", decide_conf=0.99)
    done = run(tmp_path, rules, fake_runner(flaky))
    assert done.triage["route"] == "investigate"
    assert done.triage["policy"]["existing_quarantine"] == "investigate"
    assert done.triage["policy"]["existing_quarantine_status"] == "pending team decision"
    assert done.prediction.cost.reruns > 0


def test_no_reruns_policy_needs_a_threshold(tmp_path, rules, monkeypatch):
    model_guess(monkeypatch, decide="existing_quarantine", decide_conf=0.99)
    done = run(tmp_path, rules, fake_runner(flaky), quarantine_policy="no_reruns")
    assert rules.decide_threshold is None
    assert done.triage["route"] == "investigate"  # uncalibrated: still rerun

    strict = rules.model_copy(update={"decide_threshold": 0.9})
    done = run(tmp_path, strict, never_called, quarantine_policy="no_reruns")
    assert done.triage["route"] == "no_reruns"
    assert done.verdict.verdict == "unknown" and done.prediction.action == "escalate"


def test_replay_gives_the_same_verdict(tmp_path, rules):
    first = run(tmp_path, rules, fake_runner(flaky))
    runner, order = recipe.saved_runner(first.run_dir, "MOCK")
    again = recipe.triage(
        mock_record(), rules=rules, runs_root=tmp_path / "replay", runner=runner,
        config_id="MOCK-config", mode="replay", backend=NullBackend(),
        order_override=order,
    )
    assert again.verdict == first.verdict
    assert again.prediction.cost.mode == "replay"
    assert again.prediction.cost.worker_compute_s is None
    assert again.prediction.evidence == first.prediction.evidence


def test_files_are_written_once(tmp_path, rules, monkeypatch):
    done = run(tmp_path, rules, fake_runner(flaky))
    for name in ("triage.json", "prediction.json", "recipe.json"):
        assert (done.run_dir / name).exists()
    saved = json.loads((done.run_dir / "prediction.json").read_text(encoding="utf-8"))
    assert saved == done.prediction.model_dump(mode="json")
    with pytest.raises(FileExistsError):
        recipe._write_new(done.run_dir / "prediction.json", "{}")
    with pytest.raises(FileExistsError):
        recipe._write_new(done.run_dir / "triage.json", "{}")


@pytest.mark.parametrize("order", [
    ["repeat", "environment", "isolation", "shuffled_order"],
    ["repeat", "repeat", "isolation", "shuffled_order", "xdist"],
    ["repeat", "environment", "isolation", "shuffled_order", "xdist", "bogus"],
])
def test_bad_axis_order_is_refused(order):
    with pytest.raises(ValueError):
        recipe.check_order(order)


def test_bad_model_axis_order_falls_back_to_rules(tmp_path, rules, monkeypatch):
    model_guess(monkeypatch, axis_order=["xdist", "xdist"])
    done = run(tmp_path, rules, fake_runner(flaky))
    assert done.triage["axis_order"] == rules.axis_order
    assert done.triage["axis_order_source"] == "rules"
    assert any("axis order rejected" in e for e in done.triage["errors"])


def test_model_axis_order_is_used(tmp_path, rules, monkeypatch):
    order = ["shuffled_order", "repeat", "environment", "isolation", "xdist"]
    model_guess(monkeypatch, axis_order=order, category_guess="order", category_conf=0.7)
    done = run(tmp_path, rules, fake_runner(lambda s, n: "passed"))
    assert done.triage["axis_order"] == order
    assert done.record.category_guess == "order"
    assert json.loads(
        (done.run_dir / "investigation.json").read_text(encoding="utf-8"))["order"] == order


def test_invalid_model_field_is_dropped(tmp_path, rules, monkeypatch):
    model_guess(monkeypatch, decide="ship_it", decide_conf=2.0)
    done = run(tmp_path, rules, fake_runner(flaky))
    assert done.record.decide is None and done.record.decide_conf is None
    assert any("rejected" in e for e in done.triage["errors"])


def test_rerun_all_ignores_the_infra_rule_and_the_models(tmp_path, rules, monkeypatch):
    fire_infra(monkeypatch)

    def no_models(*args, **kwargs):
        raise AssertionError("rerun_all must not call the models or retrieval")

    monkeypatch.setattr(triage_models, "guess", no_models)
    monkeypatch.setattr(retrieval, "find_similar", no_models)
    done = run(tmp_path, rules, fake_runner(flaky, failed_before_too),
               method="rerun_all", rerun_all=True,
               order_override=list(reversed(rules.axis_order)))
    assert done.triage["route"] == "investigate" and not done.record.infra_signal
    assert done.triage["axis_order"] == list(rules.axis_order)
    assert done.triage["axis_order_source"] == "rules"
    assert done.triage["method_semantics"] == recipe.METHOD_SEMANTICS["rerun_all"]
    assert done.triage["infra"]["signal"] is True  # recorded, not acted on
    assert any("not acted on" in note for note in done.triage["notes"])
    assert any("was not used" in note for note in done.triage["notes"])
    assert done.verdict.verdict == "flake" and done.prediction.cost.reruns > 0
    assert done.prediction.cost.model_calls == 0


@pytest.mark.parametrize("quarantined", [False, True])
def test_existing_quarantine_evidence_reaches_the_models(
        tmp_path, rules, monkeypatch, quarantined):
    seen = {}

    def spy(record, backend, models, **options):
        seen.update(options)
        return triage_models.TriageGuess()

    monkeypatch.setattr(triage_models, "guess", spy)
    done = run(tmp_path, rules, fake_runner(flaky, failed_before_too),
               existing_quarantine=quarantined)
    assert seen == {"existing_quarantine": quarantined}
    assert done.triage["existing_quarantine_evidence"] is quarantined


def test_ledger_and_provenance_are_saved_and_a_refusal_is_conservative(tmp_path, rules):
    from sie_mocks import CountingBackend

    from witness.sie.budget import BudgetedBackend

    models = {"classify": "MOCK-classify", "decide": "MOCK-decide"}
    budgeted = rules.model_copy(update={"models": models})
    # MOCK: 2 credits a call, cap 3: classify runs, decide is refused.
    backend = BudgetedBackend(CountingBackend(), max_credits=3, max_credits_per_request=2)
    provenance = {"backend": "MOCK", "max_credits": 3.0}
    done = recipe.triage(
        mock_record(), rules=budgeted, runs_root=tmp_path / "runs",
        runner=fake_runner(flaky, failed_before_too), config_id="MOCK", mode="fresh",
        backend=backend, provenance=provenance,
    )
    ledger = done.triage["sie_ledger"]
    assert [(e["task"], e["refused"]) for e in ledger] == [
        ("classify", False), ("decide", True)]
    assert any("credit cap" in error for error in done.triage["errors"])
    assert done.record.decide is None and done.verdict.verdict == "flake"
    saved = done.triage["provenance"]
    assert saved["backend"] == "MOCK" and saved["credits_used"] == 2.0
    assert saved["models"] == models
    assert saved["model_revisions"] == {"MOCK-classify": "MOCK-rev-1", "MOCK-decide": None}


def test_no_ledger_or_provenance_without_them(tmp_path, rules):
    done = run(tmp_path, rules, fake_runner(flaky, failed_before_too))
    assert done.triage["sie_ledger"] is None and done.triage["provenance"] is None


def timed(runner, seconds):  # MOCK: give every run a fixed elapsed time
    def run(setting, attempt, commit):
        return runner(setting, attempt, commit).model_copy(update={"duration_s": seconds})
    return run


def saved_axes(done):
    lines = (done.run_dir / "run_results.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line)["axis"] for line in lines]


def test_xdist_run_makes_worker_compute_unknown(tmp_path, rules):
    # MOCK: never reproduces, so every axis runs, xdist included.
    done = run(tmp_path, rules, timed(fake_runner(lambda s, n: "passed"), 1.5))
    assert "xdist" in saved_axes(done)
    assert done.prediction.cost.worker_compute_s is None
    assert done.triage["subprocess_elapsed_s"] == 1.5 * done.prediction.cost.reruns
    assert done.triage["subprocess_elapsed_from"] == "this run"


def test_without_xdist_worker_compute_is_the_elapsed_sum(tmp_path, rules):
    done = run(tmp_path, rules, timed(fake_runner(flaky, failed_before_too), 1.5))
    assert "xdist" not in saved_axes(done)
    expected = 1.5 * done.prediction.cost.reruns
    assert done.prediction.cost.worker_compute_s == expected
    assert done.triage["subprocess_elapsed_s"] == expected


def test_skip_models_calls_no_model_and_retrieval_only_matches(tmp_path, rules, monkeypatch):
    def no_models(*args, **kwargs):
        raise AssertionError("skip_models must not call the triage models")

    stages = []
    real = retrieval.find_similar

    def spy(*args, **kwargs):
        stages.append(kwargs.get("stage"))
        return real(*args, **kwargs)

    monkeypatch.setattr(triage_models, "guess", no_models)
    monkeypatch.setattr(retrieval, "find_similar", spy)
    done = run(tmp_path, rules, fake_runner(flaky, failed_before_too),
               method="no_model_triage", skip_models=True)
    assert stages == ["match"]
    assert done.triage["errors"] == [] and done.triage["guess"] is None
    assert "models skipped: no_model_triage" in done.triage["notes"]
    assert done.triage["models_skipped"] is True
    assert done.prediction.cost.model_calls == 0


def test_input_with_infra_signal_is_refused(tmp_path, rules):
    with pytest.raises(ValueError):
        recipe.triage(
            mock_record(infra_signal=True), rules=rules, runs_root=tmp_path,
            runner=never_called, config_id="MOCK", mode="fresh", backend=NullBackend(),
        )


def test_cli_replays_a_saved_investigation(tmp_path, rules, capsys):
    first = run(tmp_path, rules, fake_runner(flaky, failed_before_too))
    episode = tmp_path / "episode.jsonl"
    episode.write_text(json.dumps({
        "record": mock_record().model_dump(mode="json"),
        "execution_id": "0" * 64, "reported_identity": "MOCK",
        "identity_source": "pytest_node_id", "failed_at_source": "testsuite_start",
        "provenance": json.loads(
            (recipe.Path(__file__).parents[1] / "fixtures/person_b/"
             "freezegun-C001-episode.jsonl").read_text(encoding="utf-8"))["provenance"],
        "frames_omitted": 0, "log_truncated": False,
    }) + "\n", encoding="utf-8")
    rules_file = recipe.Path(__file__).parents[1] / "rules.yaml"
    code = main(["triage", "--episode", str(episode), "--runs", str(tmp_path / "cli"),
                 "--config-id", "MOCK-cli", "--replay", str(first.run_dir),
                 "--rules", str(rules_file), "--method", "no_model_triage"])
    out = capsys.readouterr().out
    assert code == 0 and "verdict: flake" in out and "action: quarantine" in out
    [run_dir] = (tmp_path / "cli").iterdir()
    saved = json.loads((run_dir / "prediction.json").read_text(encoding="utf-8"))
    assert saved["cost"]["mode"] == "replay" and saved["config_id"] == "MOCK-cli"
