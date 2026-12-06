"""Adapter contract checks; all SIE services and B execution are offline doubles."""

import argparse
import json
import sys
from types import ModuleType, SimpleNamespace

import pytest

from eval import person_b_entry as entry


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", list(sys.path))
    calls = []

    def module(name, **values):
        value = ModuleType(name)
        value.__dict__.update(values)
        monkeypatch.setitem(sys.modules, name, value)

    def build_parser():
        parser = argparse.ArgumentParser()
        run = parser.add_subparsers(dest="command", required=True).add_parser("triage")
        run.add_argument("--method", required=True)
        run.add_argument("--backend", default="none")
        run.add_argument("--episode", type=entry.Path, required=True)
        run.add_argument("--runs", type=entry.Path, required=True)
        run.add_argument("--config-id", required=True)
        run.add_argument("--rules", type=entry.Path, default=tmp_path/"rules.yaml")
        run.add_argument("--line", type=int, default=1)
        run.add_argument("--history", type=entry.Path)
        run.add_argument("--existing-quarantine", default="investigate")
        run.add_argument("--timeout", type=float, default=60)
        source = run.add_mutually_exclusive_group(required=True)
        source.add_argument("--replay", type=entry.Path)
        source.add_argument("--repo-dir", type=entry.Path)
        run.add_argument("--python", type=entry.Path)
        return parser

    record = SimpleNamespace(failure_id="TOY", test_id="test_x.py::test_x")
    rules = SimpleNamespace(axis_order=["repeat", "order", "env", "seed", "parallel"])
    saved_order = list(reversed(rules.axis_order))

    def triage(record, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(run_dir=tmp_path/"run", prediction=SimpleNamespace(
            verdict="unknown", action="escalate", cost=SimpleNamespace(model_calls=0)))

    def read_history(path):
        calls.append("history")
        return ["TOY-history"]

    class NullBackend:
        pass

    class RecordedBackend:
        pass

    clients = []

    class SIEClient:
        def __init__(self, **kwargs):
            self._client = SimpleNamespace(event_hooks={})
            self.closed = False
            clients.append(self)

        def close(self):
            self.closed = True

    class SIEBackend:
        def __init__(self, client):
            self.client = client

    class CachedBackend:
        def __init__(self, inner, cache):
            self.inner, self.cache = inner, cache

    module("witness.cli", build_parser=build_parser,
           read_episode=lambda *args: SimpleNamespace(record=record, execution_id="TOY-execution"),
           read_history=read_history)
    module("witness.recipe", triage=triage, saved_runner=lambda *args: ("saved", saved_order),
           real_runner=lambda **kwargs: "fresh")
    module("witness.sie.backend", NullBackend=NullBackend)
    module("witness.sie.recorded", RecordedBackend=RecordedBackend)
    module("witness.sie.client", SIEBackend=SIEBackend)
    module("witness.sie.cache", CachedBackend=CachedBackend)
    module("sie_sdk", SIEClient=SIEClient)
    monkeypatch.setattr("witness.rules.load_rules", lambda path: rules)
    monkeypatch.setattr(entry.subprocess, "check_output",
                        lambda command, **kwargs: b"" if "status" in command else "a"*40)
    base = ["--source", str(tmp_path), "triage", "--episode", str(tmp_path/"episode.jsonl"),
            "--runs", str(tmp_path/"runs"), "--config-id", "TOY-v2"]
    return SimpleNamespace(base=base, calls=calls, rules=rules, saved_order=saved_order,
                           clients=clients, tmp=tmp_path)


@pytest.mark.parametrize("method,backend", [
    ("no_model_triage", "none"), ("rerun_all", "none"), ("sie_assisted", "recorded"),
    ("sie_assisted", "sie"),
])
@pytest.mark.parametrize("mode", ["fresh", "replay"])
def test_dispatch_explicit_method_backend_and_rules_order(api, method, backend, mode, monkeypatch, capsys):
    monkeypatch.setenv("SIE_API_KEY", "TOY-existing-key")
    argv = api.base + ["--method", method, "--backend", backend,
                       "--history", str(api.tmp/"unused-history")]
    if mode == "fresh":
        argv += ["--repo-dir", str(api.tmp), "--python", sys.executable]
    else:
        argv += ["--replay", str(api.tmp/"saved")]
    if backend == "sie":
        key = api.tmp/"key.env"
        key.write_text("SIE_API_KEY=TOY-test-only\n")
        argv += ["--key-file", str(key), "--ledger", str(api.tmp/"ledger.json"),
                 "--cache", str(api.tmp/"cache"), "--cache-only"]
    else:
        # Any accidental SDK import fails, even with an ambient API key.
        monkeypatch.setitem(sys.modules, "sie_sdk", None)
    assert entry.main(argv) == 0
    call = api.calls[-1]
    assert call["method"] == method
    assert call["mode"] == mode
    assert call["history"] == (["TOY-history"] if method == "sie_assisted" else [])
    assert call["order_override"] == (None if mode == "fresh" else
        api.rules.axis_order if method == "rerun_all" else api.saved_order)
    provenance = call["extra"]["input"]
    assert provenance["backend"] == backend
    assert provenance["source_commit"] == "a"*40
    assert provenance["budget_ledger"] == ("ledger.json" if backend == "sie" else None)
    assert len(api.clients) == (1 if backend == "sie" else 0)
    if api.clients:
        assert api.clients[0].closed
        hooks = api.clients[0]._client.event_hooks
        assert len(hooks["request"]) == len(hooks["response"]) == 1
    assert entry.os.environ["SIE_API_KEY"] == "TOY-existing-key"
    assert json.loads(capsys.readouterr().out)["reservations_total"] == 0


@pytest.mark.parametrize("method,backend", [
    ("no_model_triage", "sie"), ("no_model_triage", "recorded"),
    ("rerun_all", "sie"), ("rerun_all", "recorded"),
    ("sie_assisted", "none"), ("witness_triage", "none"),
])
def test_invalid_pairs_fail_before_credentials_or_execution(api, method, backend):
    with pytest.raises(SystemExit) as error:
        entry.main(api.base + ["--method", method, "--backend", backend,
                              "--replay", str(api.tmp)])
    assert error.value.code == 2
    assert not api.calls and not api.clients
    assert not (api.tmp/"ledger.json").exists()


def test_missing_method_and_missing_live_options_fail_before_sdk(api):
    for argv in (["--replay", str(api.tmp)],
                 ["--method", "sie_assisted", "--backend", "sie", "--replay", str(api.tmp)],
                 ["--method", "rerun_all", "--backend", "none", "--repo-dir", str(api.tmp)],
                 ["--method", "no_model_triage", "--backend", "none",
                  "--replay", str(api.tmp), "--key-file", str(api.tmp/"missing")]):
        with pytest.raises(SystemExit):
            entry.main(api.base + argv)
    assert not api.calls and not api.clients


def test_legacy_cli_cannot_be_scored_under_new_method_labels(capsys):
    parser = argparse.ArgumentParser()
    legacy = SimpleNamespace(method="no_model_triage")
    with pytest.raises(SystemExit):
        entry.validate_triage_args(parser, legacy, ["--method", "no_model_triage"])
    assert "checkout needs the explicit --method/--backend CLI update" in capsys.readouterr().err


def test_sdk_setup_failure_restores_ambient_key(api, monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("TOY SDK setup failed")

    monkeypatch.setattr(sys.modules["sie_sdk"], "SIEClient", fail)
    monkeypatch.setenv("SIE_API_KEY", "TOY-original")
    key = api.tmp/"key.env"
    key.write_text("SIE_API_KEY=TOY-replacement\n")
    with pytest.raises(RuntimeError, match="TOY SDK setup"):
        entry.main(api.base + ["--method", "sie_assisted", "--backend", "sie",
            "--replay", str(api.tmp), "--key-file", str(key),
            "--ledger", str(api.tmp/"ledger.json"), "--cache", str(api.tmp/"cache")])
    assert entry.os.environ["SIE_API_KEY"] == "TOY-original"
    assert not api.calls
