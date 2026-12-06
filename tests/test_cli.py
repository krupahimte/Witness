"""The CLI's --method / --backend / --quarantined wiring, with MOCK runs."""

import json
from pathlib import Path

import pytest
from conftest import fake_runner, mock_record

from witness import recipe
from witness.sie import factory
from witness.cli import main
from witness.sie.backend import NullBackend

ROOT = Path(__file__).parents[1]


def flaky(setting, n):  # MOCK: fails twice, then passes
    return "failed" if n <= 2 else "passed"


def failed_before_too(n):  # MOCK: same failure on the last good commit
    return "failed"


@pytest.fixture
def saved(tmp_path, rules):
    """A MOCK saved run dir to replay, and an episode file for the same record."""
    first = recipe.triage(
        mock_record(), rules=rules, runs_root=tmp_path / "saved",
        runner=fake_runner(flaky, failed_before_too), config_id="MOCK",
        mode="fresh", backend=NullBackend(),
    )
    episode = tmp_path / "episode.jsonl"
    episode.write_text(json.dumps({
        "record": mock_record().model_dump(mode="json"),
        "execution_id": "0" * 64, "reported_identity": "MOCK",
        "identity_source": "pytest_node_id", "failed_at_source": "testsuite_start",
        "provenance": json.loads(
            (ROOT / "fixtures/person_b/freezegun-C001-episode.jsonl")
            .read_text(encoding="utf-8"))["provenance"],
        "frames_omitted": 0, "log_truncated": False,
    }) + "\n", encoding="utf-8")
    return episode, first.run_dir


def cli(tmp_path, saved, *extra):
    episode, run_dir = saved
    return main(["triage", "--episode", str(episode), "--runs", str(tmp_path / "cli"),
                 "--config-id", "MOCK-cli", "--replay", str(run_dir),
                 "--rules", str(ROOT / "rules.yaml"), *extra])


def only_triage(tmp_path):
    [run_dir] = (tmp_path / "cli").iterdir()
    return json.loads((run_dir / "triage.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("method", "backend"), [
    ("no_model_triage", "sie"),
    ("no_model_triage", "recorded"),
    ("sie_assisted", "none"),
    ("rerun_all", "sie"),
    ("rerun_all", "recorded"),
])
def test_invalid_method_backend_pair_stops_before_writing(
        tmp_path, saved, capsys, method, backend):
    with pytest.raises(SystemExit) as stopped:
        cli(tmp_path, saved, "--method", method, "--backend", backend)
    assert stopped.value.code == 2
    assert f"--method {method} needs --backend" in capsys.readouterr().err
    assert not (tmp_path / "cli").exists()


def test_invalid_pair_with_default_backend(tmp_path, saved, capsys):
    with pytest.raises(SystemExit):
        cli(tmp_path, saved, "--method", "sie_assisted")
    assert "needs --backend sie or recorded, not none" in capsys.readouterr().err
    assert not (tmp_path / "cli").exists()


@pytest.mark.parametrize("method", [None, "witness_triage"])
def test_method_is_required_and_checked(tmp_path, saved, method):
    with pytest.raises(SystemExit) as stopped:
        cli(tmp_path, saved, *(["--method", method] if method else []))
    assert stopped.value.code == 2
    assert not (tmp_path / "cli").exists()


SIE = ("--method", "sie_assisted", "--backend", "sie")


@pytest.mark.parametrize("caps", [
    (), ("--sie-max-credits", "5"), ("--sie-max-credits-per-request", "2"),
])
def test_live_sie_without_both_caps_is_refused(tmp_path, saved, monkeypatch, capsys, caps):
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setattr(factory, "sdk_available", lambda: True)
    with pytest.raises(SystemExit) as stopped:
        cli(tmp_path, saved, *SIE, *caps)
    assert stopped.value.code == 2
    assert "needs --sie-max-credits and --sie-max-credits-per-request" in capsys.readouterr().err
    assert not (tmp_path / "cli").exists()


def test_live_sie_without_a_key_stops_before_writing(tmp_path, saved, monkeypatch, capsys):
    monkeypatch.delenv("SIE_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        cli(tmp_path, saved, *SIE, "--sie-max-credits", "5", "--sie-max-credits-per-request", "2")
    assert "SIE_API_KEY" in capsys.readouterr().err
    assert not (tmp_path / "cli").exists()


@pytest.mark.parametrize("cap", ["0", "-1"])
def test_live_sie_with_a_non_positive_cap_is_refused(tmp_path, saved, monkeypatch, cap):
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setattr(factory, "sdk_available", lambda: True)
    with pytest.raises(SystemExit):
        cli(tmp_path, saved, *SIE, "--sie-max-credits", cap, "--sie-max-credits-per-request", "2")
    assert not (tmp_path / "cli").exists()


def test_caps_without_live_sie_are_refused(tmp_path, saved, capsys):
    with pytest.raises(SystemExit):
        cli(tmp_path, saved, "--method", "no_model_triage", "--sie-max-credits", "5")
    assert "only used with --backend sie" in capsys.readouterr().err
    assert not (tmp_path / "cli").exists()


def test_rerun_all_records_its_semantics(tmp_path, saved, rules):
    assert cli(tmp_path, saved, "--method", "rerun_all") == 0
    details = only_triage(tmp_path)
    assert details["method"] == "rerun_all" and details["rerun_all"] is True
    assert details["method_semantics"] == recipe.METHOD_SEMANTICS["rerun_all"]
    assert details["axis_order"] == list(rules.axis_order)
    assert details["guess"] is None and details["retrieval"] is None


def test_quarantined_flag_is_recorded(tmp_path, saved):
    assert cli(tmp_path, saved, "--method", "no_model_triage", "--quarantined") == 0
    details = only_triage(tmp_path)
    assert details["existing_quarantine_evidence"] is True
    assert details["input"]["quarantined"] is True
    assert details["errors"] == [] and details["models_skipped"] is True
    assert "models skipped: no_model_triage" in details["notes"]
    assert details["input"]["backend"] == "none"
    assert details["sie_ledger"] is None
    assert details["provenance"]["backend"] == "none"
    assert details["provenance"]["credits_used"] is None
    assert details["provenance"]["redaction_version"]


def test_sie_assisted_with_recorded_backend_runs(tmp_path, saved):
    assert cli(tmp_path, saved, "--method", "sie_assisted", "--backend", "recorded") == 0
    details = only_triage(tmp_path)
    assert details["input"]["backend"] == "recorded"
    assert details["existing_quarantine_evidence"] is False
    assert details["method_semantics"] == recipe.METHOD_SEMANTICS["sie_assisted"]


def test_concurrent_file_is_loaded_and_counted(tmp_path, saved):
    line = {"failure_id": "MOCK-other", "repo": "MOCK/repo", "test_id": "t.py::test_b",
            "failed_at": "2026-12-01T10:00:00+00:00", "error_signature": "MOCK error"}
    path = tmp_path / "concurrent.jsonl"
    path.write_text(json.dumps(line) + "\n", encoding="utf-8")
    assert cli(tmp_path, saved, "--method", "no_model_triage", "--concurrent", str(path)) == 0
    assert only_triage(tmp_path)["input"]["concurrent_count"] == 1


def test_bad_concurrent_line_is_one_line_error(tmp_path, saved):
    path = tmp_path / "concurrent.jsonl"
    path.write_text("{bad\n", encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        cli(tmp_path, saved, "--method", "no_model_triage", "--concurrent", str(path))
    assert "line 1" in str(stopped.value.code) and "\n" not in str(stopped.value.code)
    assert not (tmp_path / "cli").exists()


@pytest.mark.parametrize("config_id", ["", "   "])
def test_empty_config_id_is_refused_before_writing(tmp_path, saved, capsys, config_id):
    episode, run_dir = saved
    with pytest.raises(SystemExit) as stopped:
        main(["triage", "--episode", str(episode), "--runs", str(tmp_path / "cli"),
              "--config-id", config_id, "--replay", str(run_dir),
              "--rules", str(ROOT / "rules.yaml"), "--method", "no_model_triage"])
    assert stopped.value.code == 2
    assert "--config-id must not be empty" in capsys.readouterr().err
    assert not (tmp_path / "cli").exists()


@pytest.mark.parametrize("flag", ["--episode", "--replay", "--history", "--concurrent"])
def test_missing_input_is_a_one_line_error(tmp_path, saved, flag):
    episode, run_dir = saved
    given = {"--episode": str(episode), "--replay": str(run_dir)}
    given[flag] = str(tmp_path / "absent")
    argv = ["triage", "--runs", str(tmp_path / "cli"), "--config-id", "MOCK",
            "--rules", str(ROOT / "rules.yaml"), "--method", "no_model_triage"]
    for name, value in given.items():
        argv += [name, value]
    with pytest.raises(SystemExit) as stopped:
        main(argv)
    message = str(stopped.value.code)
    assert message == f"error: not found: {flag} {tmp_path / 'absent'}"
    assert not (tmp_path / "cli").exists()


def test_replay_folder_without_saved_runs_is_a_one_line_error(tmp_path, saved):
    empty = tmp_path / "empty"
    empty.mkdir()
    episode, _ = saved
    with pytest.raises(SystemExit) as stopped:
        main(["triage", "--episode", str(episode), "--runs", str(tmp_path / "cli"),
              "--config-id", "MOCK", "--replay", str(empty), "--method", "no_model_triage",
              "--rules", str(ROOT / "rules.yaml")])
    assert str(stopped.value.code).startswith(f"error: cannot replay {empty}")
    assert "\n" not in str(stopped.value.code)
    assert not (tmp_path / "cli").exists()
