import hashlib
from pathlib import Path

import pytest

from eval import controlled_cases as controls
from eval.sie_budget import BudgetExceeded, TrialBudget


def test_control_rejects_test_modification(tmp_path, monkeypatch):
    monkeypatch.setattr(controls, "git", lambda *args: "freezegun/api.py\ntests/test_class_import.py")
    case = dict(case_id="E101", parent_commit=controls.BASE, test_id=controls.NODE, commit="a"*40)
    with pytest.raises(ValueError, match="beyond the product"):
        controls.verify_manifest(tmp_path, [case])


def test_control_rechecks_xml_instead_of_trusting_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(controls, "git", lambda *args: "freezegun/api.py")
    folder = tmp_path/"E101"/"evidence"
    folder.mkdir(parents=True)
    xml = b'<testsuite><testcase classname="tests.test_class_import" name="test_import_after_start"/></testsuite>'
    (folder/"parent.xml").write_bytes(xml)
    row = dict(artifact="parent.xml", artifact_sha256=hashlib.sha256(xml).hexdigest(),
               outcome="failed", exit_status=1)
    case = dict(case_id="E101", parent_commit=controls.BASE, test_id=controls.NODE,
                commit="a"*40, parent=[row, row])
    with pytest.raises(ValueError, match="raw control evidence changed"):
        controls.verify_manifest(tmp_path, [case])


def test_invalid_settlement_stops_future_requests_after_restart(tmp_path):
    ledger = tmp_path/"ledger.json"
    trial = TrialBudget(ledger)
    trial.reserve("/v1/extract/toy", b"TOY", {"estimated_credits": 1})
    with pytest.raises(BudgetExceeded, match="above-quote"):
        trial.settle(1, 2)
    restarted = TrialBudget(ledger)
    with pytest.raises(BudgetExceeded, match="halted"):
        restarted.reserve("/v1/extract/toy", b"TOY", {"estimated_credits": 1})
