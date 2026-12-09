"""`witness scan` with --method / --backend / credit caps (opt-in SIE).

Risks: a scan spends past its cap because each test gets its own budget, a bad
flag pair or a missing key is only noticed after cloning, or a run labelled
sie_assisted ran with no models at all.

Everything here is MOCK: the target, the JUnit XML, the runner (from
test_scan_cli) and the SIE backend (MockSIE below). No network, no SDK, no key.
"""

import json
from pathlib import Path

import pytest

from test_scan_cli import Mock, mock  # noqa: F401 - mock is a fixture
from witness import cli
from witness.scan.models import ScanResult
from witness.scan.report import write_summary
from witness.sie import factory
from witness.sie.backend import Classified, ModelCall

ROOT = Path(__file__).parents[1]
SIE_RULES = ROOT / "rules-sie.yaml"
PLAIN_RULES = ROOT / "rules.yaml"

TWO_FAIL = [("tests.test_a", "test_one", "AssertionError: MOCK one"),
            ("tests.test_a", "test_two", "ValueError: MOCK two"),
            ("tests.test_a", "test_ok", None)]
TWO_IDS = ["tests/test_a.py::test_one", "tests/test_a.py::test_two",
           "tests/test_a.py::test_ok"]


class MockSIE:
    """MOCK stand-in for SIEBackend: classify and decide only, 1 credit a request.

    Scores are invented (0.5 for every class) and mean nothing."""

    instances: list["MockSIE"] = []

    def __init__(self):
        self.calls: list[str] = []
        MockSIE.instances.append(self)

    def revision(self, model):
        return "MOCK-rev"

    def _call(self, model, task, items):
        self.calls.append(task)
        return ModelCall(model=model, revision="MOCK-rev", task=task, items=items,
                         cached=False, latency_s=0.1, credits=1.0,
                         request_id=f"MOCK-{len(self.calls)}")

    def classify(self, model, texts, classes):
        return ([Classified([(c, 0.5) for c in classes]) for _ in texts],
                self._call(model, "classify", len(texts)))

    def decide(self, model, texts, choices):
        return ([Classified([(c, 0.5) for c in choices]) for _ in texts],
                self._call(model, "decide", len(texts)))


@pytest.fixture
def sie(monkeypatch):
    """A MOCK key and SDK, and MockSIE in place of the live client."""
    MockSIE.instances = []
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setattr(factory, "sdk_available", lambda: True)
    monkeypatch.setattr(factory, "SIEBackend", MockSIE)
    return MockSIE


def run(tmp_path, *extra, rules=SIE_RULES):
    out = tmp_path / "scan-out"
    code = cli.main(["scan", "--repo", "MOCK/repo", "--ref", "main", "--out", str(out),
                     "--rules", str(rules), *extra])
    return code, out


def read(out, name):
    return json.loads((out / name).read_text(encoding="utf-8"))


def caps(total, per_request):
    return ("--sie-max-credits", str(total), "--sie-max-credits-per-request", str(per_request))


SIE = ("--method", "sie_assisted", "--backend", "sie")


# ---- bad input stops before cloning ---------------------------------------------

@pytest.mark.parametrize("flags, message", [
    (("--method", "sie_assisted"), "needs --backend sie or recorded, not none"),
    (("--method", "no_model_triage", "--backend", "sie", *caps(5, 1)),
     "needs --backend none, not sie"),
    (("--method", "rerun_all", "--backend", "sie", *caps(5, 1)),
     "needs --backend none, not sie"),
    ((*SIE,), "needs --sie-max-credits and --sie-max-credits-per-request"),
    ((*SIE, "--sie-max-credits", "5"),
     "needs --sie-max-credits and --sie-max-credits-per-request"),
    ((*SIE, "--sie-max-credits-per-request", "1"),
     "needs --sie-max-credits and --sie-max-credits-per-request"),
    ((*SIE, *caps(0, 1)), "must be above 0"),
    ((*SIE, *caps(5, -1)), "must be above 0"),
    (("--sie-max-credits", "5"), "only used with --backend sie"),
    (("--method", "sie_assisted", "--backend", "recorded", *caps(5, 1)),
     "only used with --backend sie"),
    (("--sie-cache", "MOCK-cache"), "--sie-cache is only used with --backend sie"),
])
def test_bad_method_backend_or_caps_stop_before_cloning(tmp_path, mock, sie, capsys,
                                                         flags, message):
    m = mock(TWO_FAIL, TWO_IDS)
    with pytest.raises(SystemExit) as stop:
        run(tmp_path, *flags)
    assert stop.value.code == 2
    assert message in capsys.readouterr().err
    assert m.prepared == {} and not (tmp_path / "scan-out").exists()
    assert sie.instances == []


def test_no_key_is_a_clear_error_before_cloning(tmp_path, mock, sie, monkeypatch, capsys):
    monkeypatch.delenv("SIE_API_KEY")
    m = mock(TWO_FAIL, TWO_IDS)
    with pytest.raises(SystemExit) as stop:
        run(tmp_path, *SIE, *caps(5, 1))
    assert stop.value.code == 2
    assert "SIE_API_KEY" in capsys.readouterr().err
    assert m.prepared == {} and not (tmp_path / "scan-out").exists()


def test_sie_assisted_with_no_model_slots_is_refused_before_cloning(tmp_path, mock, sie,
                                                                    capsys):
    m = mock(TWO_FAIL, TWO_IDS)
    with pytest.raises(SystemExit) as stop:
        run(tmp_path, *SIE, *caps(5, 1), rules=PLAIN_RULES)  # rules.yaml: models: {}
    assert stop.value.code == 2
    assert "--rules rules-sie.yaml" in capsys.readouterr().err
    assert m.prepared == {} and not (tmp_path / "scan-out").exists()


def test_some_missing_slots_warn_and_are_listed(tmp_path, mock, sie, capsys):
    text = SIE_RULES.read_text(encoding="utf-8")
    partial = tmp_path / "rules-partial.yaml"
    partial.write_text("\n".join(line for line in text.splitlines()
                                 if not line.strip().startswith(("embed:", "rerank:"))),
                       encoding="utf-8")
    mock(TWO_FAIL, TWO_IDS)
    code, out = run(tmp_path, *SIE, *caps(10, 1), rules=partial)
    assert code == 0
    assert "sets no model for embed, rerank" in capsys.readouterr().err
    assert read(out, "scan-details.json")["sie"]["missing_slots"] == ["embed", "rerank"]
    assert "Missing model slots (conservative route): embed, rerank" in (
        out / "summary.md").read_text(encoding="utf-8")


# ---- one budget for the whole scan ----------------------------------------------

def test_two_failing_tests_share_one_budget(tmp_path, mock, sie, capsys):
    mock(TWO_FAIL, TWO_IDS)
    code, out = run(tmp_path, *SIE, *caps(10, 1))
    assert code == 0
    assert len(sie.instances) == 1  # one backend for the scan, not one per test
    assert sie.instances[0].calls == ["classify", "decide", "classify", "decide"]

    details = read(out, "scan-details.json")
    info = details["sie"]
    assert details["method"] == "sie_assisted" and details["backend"] == "sie"
    assert info["credits_used"] == 4.0 and info["credits_unknown"] is False
    assert info["max_credits"] == 10.0 and info["max_credits_per_request"] == 1.0
    assert info["cap_reached"] is False and info["model_calls"] == 4
    assert len(info["ledger"]) == 4 and not any(e["refused"] for e in info["ledger"])
    assert info["provenance"]["credits_used"] == 4.0
    assert info["provenance"]["model_revisions"]["fastino/GLiNER2.5-Decide"] == "MOCK-rev"
    first, second = details["tests"][:2]
    assert first["ledger_range"] == [0, 2] and second["ledger_range"] == [2, 4]
    assert first["credits_used_after"] == 2.0 and second["credits_used_after"] == 4.0
    # Each triage.json holds the ledger as it stood after that test (cumulative).
    triage = json.loads((out / second["run_dir"] / "triage.json").read_text(encoding="utf-8"))
    assert triage["method"] == "sie_assisted" and len(triage["sie_ledger"]) == 4

    summary = (out / "summary.md").read_text(encoding="utf-8")
    assert "Method: sie\\_assisted" in summary and "Backend: sie" in summary
    assert "Credits used / cap: 4 / 10" in summary
    assert read(out, "summary.json")["run"]["credits_used"] == 4.0
    assert "credits: 4 / 10" in capsys.readouterr().out


def test_cap_reached_mid_scan_takes_the_conservative_route(tmp_path, mock, sie, capsys):
    mock(TWO_FAIL, TWO_IDS)
    code, out = run(tmp_path, *SIE, *caps(2, 1))  # room for exactly one test's 2 calls
    assert code == 0
    assert sie.instances[0].calls == ["classify", "decide"]  # test 2 never reached SIE

    details = read(out, "scan-details.json")
    info = details["sie"]
    assert info["credits_used"] == 2.0 and info["cap_reached"] is True
    refused = [e for e in info["ledger"] if e["refused"]]
    assert [e["task"] for e in refused] == ["classify", "decide"]
    assert all("would pass the cap of 2" in e["error"] for e in refused)

    second = details["tests"][1]
    assert second["triaged"] is True and second["route"] == "investigate"
    assert second["model_errors"] >= 1 and second["ledger_range"] == [2, 4]
    triage = json.loads((out / second["run_dir"] / "triage.json").read_text(encoding="utf-8"))
    assert any("SIE credit cap" in error for error in triage["errors"])
    assert triage["guess"]["category_guess"] is None and triage["guess"]["decide"] is None
    assert triage["axis_order_source"] == "rules" and triage["run_ids"]  # still rerun
    assert "cap reached" in (out / "summary.md").read_text(encoding="utf-8")
    assert "cap reached" in capsys.readouterr().out


# ---- cache folder ---------------------------------------------------------------

def test_cache_defaults_to_the_scan_folder(tmp_path, mock, sie):
    mock(TWO_FAIL, TWO_IDS)
    code, out = run(tmp_path, *SIE, *caps(10, 1))
    info = read(out, "scan-details.json")["sie"]
    assert Path(info["cache_dir"]) == (out / "sie-cache").resolve()
    assert any((out / "sie-cache").rglob("*.json"))
    assert info["cache_hits"] == 0
    assert "cache: sie-cache" in (out / "summary.md").read_text(encoding="utf-8")


def test_sie_cache_flag_overrides_and_is_reused(tmp_path, mock, sie):
    cache = tmp_path / "shared-cache"
    mock(TWO_FAIL, TWO_IDS)
    run(tmp_path, *SIE, *caps(10, 1), "--sie-cache", str(cache))
    second = tmp_path / "again"
    second.mkdir()
    code, out = run(second, *SIE, *caps(10, 1), "--sie-cache", str(cache))
    info = read(out, "scan-details.json")["sie"]
    assert Path(info["cache_dir"]) == cache.resolve()
    assert info["cache_hits"] == 4 and info["credits_used"] == 0.0
    assert "outside the scan folder" in (out / "summary.md").read_text(encoding="utf-8")


# ---- the default stays model-free --------------------------------------------------

def test_default_scan_is_no_model_triage_with_backend_none(tmp_path, mock, sie):
    mock(TWO_FAIL, TWO_IDS)
    code, out = run(tmp_path, rules=PLAIN_RULES)
    assert code == 0 and sie.instances == []
    details = read(out, "scan-details.json")
    assert details["method"] == "no_model_triage" and details["backend"] == "none"
    assert details["sie"]["ledger"] is None and details["sie"]["credits_used"] == 0.0
    assert r"Credits used / cap: not applicable \(backend none\)" in (
        out / "summary.md").read_text(encoding="utf-8")


def test_rerun_all_scan_is_passed_through(tmp_path, mock):
    mock(TWO_FAIL, TWO_IDS)
    code, out = run(tmp_path, "--method", "rerun_all", rules=PLAIN_RULES)
    assert code == 0
    entry = read(out, "scan-details.json")["tests"][0]
    triage = json.loads((out / entry["run_dir"] / "triage.json").read_text(encoding="utf-8"))
    assert triage["method"] == "rerun_all" and triage["rerun_all"] is True


# ---- report -----------------------------------------------------------------------

def test_summary_without_run_info_is_unchanged(tmp_path):
    result = ScanResult("tests/test_a.py::test_one", "unknown", "escalate", "MOCK", {}, None,
                        None)
    md, js = write_summary([result], tmp_path, repo="MOCK/repo", ref="a" * 40, last_good=None)
    assert "Method:" not in md.read_text(encoding="utf-8")
    assert "run" not in json.loads(js.read_text(encoding="utf-8"))


def test_summary_marks_unknown_credits_and_recorded_backend(tmp_path):
    unknown = {"method": "sie_assisted", "backend": "sie", "max_credits": 5.0,
               "max_credits_per_request": 1.0, "credits_used": None, "cache_dir": None,
               "cache_hits": 0, "model_calls": 1, "missing_slots": []}
    md, _ = write_summary([], tmp_path / "a", repo="MOCK/repo", ref="r", last_good=None,
                          run_info=unknown)
    assert r"Credits used / cap: unknown \(a charge was not reported\) / 5" in (
        md.read_text(encoding="utf-8"))
    recorded = {"method": "sie_assisted", "backend": "recorded", "credits_used": 0.0}
    md, _ = write_summary([], tmp_path / "b", repo="MOCK/repo", ref="r", last_good=None,
                          run_info=recorded)
    assert r"0 / n/a \(recorded responses, no spend\)" in md.read_text(encoding="utf-8")
