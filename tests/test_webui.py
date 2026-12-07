"""The web UI (webui/): pages match the run folders, text is escaped, actions need
the server's token, and tampering shows. No SIE and no GitHub: nothing here calls
either, and the only process a test starts is a local Python that prints a line.
"""

import http.client
import json
import shutil
import sys
import threading
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

import pytest

from webui import actions
from webui.__main__ import serve
from webui.data import WEB_LOG, list_folders, load
from webui.listing import render_list
from webui.page import render
from webui.tools import expiry_state, quarantines_page
from witness.audit import AuditLog, audited_action, verify_audit
from witness.agent import NoGuard

FIXTURES = Path(__file__).parent / "fixtures" / "webui"
REGRESSION = "20261206T181858Z-dbdb120a"
FLAKE = "20261206T181929Z-1a9a12b1"
UNKNOWN = "20261207T080000Z-unknown0"
RUNNING = "20261207T090000Z-running0"
DAMAGED = "20261207T070000Z-damaged0"


@pytest.fixture
def runs(tmp_path):
    root = tmp_path / "runs"
    shutil.copytree(FIXTURES, root, ignore=shutil.ignore_patterns(".gitattributes"))
    return root


def page(root: Path, name: str) -> str:
    inv = load(root / name)
    return render(inv, [(inv.folder, inv.test_id or inv.folder, "none")])


# ---- pages against files ---------------------------------------------------------------------


def test_list_shows_each_saved_verdict_and_who_waits(runs):
    # Risk: the list says something the run folders do not.
    invs = [load(f) for f in list_folders(runs)]
    html = render_list(invs, "all", str(runs))
    for name in (REGRESSION, FLAKE, UNKNOWN):
        report = json.loads((runs / name / "agent_report.json").read_text(encoding="utf-8"))
        assert f'lv-{report["verdict"]["verdict"]}' in html
    assert html.count('class="ap wait"') == 1 + sum(1 for i in invs if actions_waiting(i))
    assert "lv-running" in html  # the folder still being written
    flake_only = render_list(invs, "flake", str(runs))
    assert flake_only.count("<tr class") == 1


def actions_waiting(inv) -> bool:
    return bool(inv.needs_approval) and not inv.approvals and not inv.prs


def test_detail_matches_the_saved_verdict_and_evidence(runs):
    report = json.loads((runs / REGRESSION / "agent_report.json").read_text(encoding="utf-8"))
    html = page(runs, REGRESSION)
    assert "decided by the harness under rule 4, not by a model" in html
    assert f'Open the {len(report["verdict"]["evidence"])} evidence runs' in html
    lines = (runs / REGRESSION / "run_results.jsonl").read_text(encoding="utf-8").splitlines()
    assert html.count('<tr id="run-') == len(lines)
    assert "Written by code from the evidence" in html  # explanation_source: code


def test_damaged_lines_are_reported_not_skipped(runs):
    html = page(runs, DAMAGED)
    assert 'class="integrity" role="alert"' in html and "damaged" in html


# ---- escaping ---------------------------------------------------------------------------------


def test_script_in_a_test_name_or_output_is_escaped(runs):
    folder = runs / "20261208T000000Z-escape00"
    folder.mkdir()
    evil = "tests/x.py::test_<script>alert(1)</script>"
    AuditLog(folder).record("investigation_start", "witness", f"investigating {evil}",
                            {"failure_id": "F<img src=x>", "test_id": evil, "repo": "r"})
    for html in (page(runs, folder.name),
                 render_list([load(f) for f in list_folders(runs)], "all", str(runs))):
        assert "<script>alert" not in html and "<img src=x>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


# ---- live updates -----------------------------------------------------------------------------


def test_a_run_appended_while_running_shows_on_the_next_render(runs):
    before = page(runs, RUNNING)
    assert 'data-live="4000"' in before
    line = (runs / REGRESSION / "run_results.jsonl").read_text(encoding="utf-8").splitlines()[-1]
    with (runs / RUNNING / "run_results.jsonl").open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    after = page(runs, RUNNING)
    assert after.count('<tr id="run-') == before.count('<tr id="run-') + 1


# ---- tampering ---------------------------------------------------------------------------------


def test_a_tampered_audit_log_shows_as_broken(runs):
    assert "chain intact" in page(runs, FLAKE)
    log = runs / FLAKE / "audit.jsonl"
    text = log.read_text(encoding="utf-8")
    log.write_text(text.replace('"verdict":"flake"', '"verdict":"regression"', 1)
                   if '"verdict":"flake"' in text else text.replace("enough_evidence", "budget_used", 1),
                   encoding="utf-8")
    assert verify_audit(runs / FLAKE)[1]  # the check itself sees it
    assert "chain broken" in page(runs, FLAKE)
    row = render_list([load(runs / FLAKE)], "all", str(runs))
    assert "Audit chain broken" in row


# ---- command checks and the allowlist ------------------------------------------------------------


def test_a_denied_command_check_shows_denied_in_red(runs):
    folder = runs / "20261208T000000Z-propose0"
    folder.mkdir()
    audited_action(AuditLog(folder), ["rm", "tests/test_cache.py"], "remove the flaky test", NoGuard())
    html = page(runs, folder.name)
    assert '<p class="cw">Denied</p>' in html and "rm deletes files" in html
    assert 'class="a-agent denied"' in html  # the audit entry is marked
    assert "Command check" in render_list([load(folder)], "all", str(runs))


@pytest.mark.parametrize("command, allowed, layer", [
    ("rm tests/test_cache.py", False, "hard_deny"),
    ("git push origin main", False, "hard_deny"),
    ("bash -c 'ls; rm -rf /'", False, "hard_deny"),
    ("curl https://example.com", False, "default_deny"),
    ("git -c core.hooksPath=/dev/null push origin witness/quarantine-t-20261220", True, "allow_rule"),
])
def test_allowlist_check_reports_the_layer(command, allowed, layer):
    result = actions.check_command(command)
    assert (result.allowed, result.layer) == (allowed, layer)


def test_allowlist_check_treats_shell_symbols_as_text():
    result = actions.check_command("pytest ; rm -rf /")
    assert ";" in result.argv and not result.allowed


# ---- quarantines --------------------------------------------------------------------------------


def test_expiry_states():
    today = date(2026, 12, 10)
    assert expiry_state("2026-12-20", today)[0] == "active"
    assert expiry_state("2026-12-12", today)[0] == "soon"
    assert expiry_state("2026-12-09", today)[0] == "expired"
    assert expiry_state(None, today)[0] == "none"


def test_quarantines_page_lists_the_flake_proposal(runs):
    html = quarantines_page([load(f) for f in list_folders(runs)], date(2026, 12, 19))
    assert "test_cache_is_warm" in html and "Draft, waiting for a person" in html
    assert "ex-soon" in html  # 2026-12-20 is one day away


# ---- the server: token, host, secrets, web audit log ------------------------------------------------


@pytest.fixture
def server(runs, tmp_path):
    srv = serve(runs, 0, tmp_path / "demo", [])
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def request(srv, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    hdrs = dict(headers or {})
    if body is not None:
        body = urlencode(body)
        hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
    conn.request(method, path, body=body, headers=hdrs)
    res = conn.getresponse()
    return res.status, res.read().decode("utf-8"), dict(res.getheaders())


def token_of(srv) -> str:
    _, html, _ = request(srv, "GET", "/allowlist")
    return html.split('name="token" value="', 1)[1].split('"', 1)[0]


def test_actions_need_the_servers_token(server):
    assert request(server, "POST", "/allowlist", {"cmd": "ls"})[0] == 403
    assert request(server, "POST", "/allowlist", {"cmd": "ls", "token": "guess"})[0] == 403
    token = token_of(server)
    status, html, _ = request(server, "POST", "/allowlist", {"cmd": "rm x", "token": token})
    assert status == 200 and "rm deletes files" in html
    other_site = {"Origin": "http://evil.example"}
    assert request(server, "POST", "/allowlist", {"cmd": "ls", "token": token}, other_site)[0] == 403


def test_other_host_names_are_refused(server):
    # DNS rebinding: another name that resolves to 127.0.0.1.
    assert request(server, "GET", "/", headers={"Host": "evil.example"})[0] == 421


def test_pages_carry_a_strict_policy(server):
    _, _, headers = request(server, "GET", "/")
    assert "form-action 'self'" in headers["Content-Security-Policy"]
    assert headers["X-Frame-Options"] == "DENY"


def test_a_bad_start_runs_nothing_and_logs_nothing(server, runs):
    token = token_of(server)
    status, html, _ = request(server, "POST", "/start",
                              {"token": token, "record": "nope", "repo": str(runs / "missing")})
    assert status == 422 and "Nothing was started." in html
    assert not (runs / WEB_LOG / "audit.jsonl").exists()


def test_the_sie_key_never_reaches_a_page(server, monkeypatch):
    monkeypatch.setenv("SIE_API_KEY", "sk-test-not-real-7f3a")
    _, html, _ = request(server, "GET", "/start")
    assert "sk-test-not-real-7f3a" not in html


def test_a_web_action_is_logged_as_a_person_via_web_before_it_starts(runs):
    jobs = actions.Jobs(runs)
    job = jobs.start("demo-build", "test", [sys.executable, "-c", "print('ran')"], "a test action")
    for _ in range(100):
        if job.exit_code is not None:
            break
        time.sleep(0.05)
    assert "ran" in job.output()
    entries, problems = verify_audit(runs / WEB_LOG)
    assert not problems and len(entries) == 1
    assert entries[0].actor == "human" and entries[0].details["via"] == "web"
    assert WEB_LOG not in {f.name for f in list_folders(runs)}  # never listed as a run


# ---- triage replay folders (python -m witness triage) and the diff page -------------------------

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def c001(tmp_path):
    """The demo's C001 step: a no-model replay of the saved run. No test runs, no model call."""
    from witness.cli import main
    root = tmp_path / "triage-runs"
    code = main(["triage", "--method", "no_model_triage", "--backend", "none",
                 "--episode", str(ROOT / "fixtures" / "person_b" / "freezegun-C001-episode.jsonl"),
                 "--replay", str(ROOT / "fixtures" / "person_b" / "C001-saved-run"),
                 "--runs", str(root), "--config-id", "test-c001-replay"])
    assert code == 0
    (folder,) = list_folders(root)
    return folder


def test_a_replayed_unknown_says_no_reproduction_and_no_model_ran(c001):
    # Risk: the page implies a model took part, or frames "did not recur" as "no evidence".
    html = page(c001.parent, c001.name)
    assert "No reproduction:" in html and "the failure did not recur" in html
    assert "Proposed by models" not in html and "No model was used" in html
    assert "Open the 14 saved runs" in html and "this verdict needed none" not in html
    assert "Replayed from saved runs" in html


def test_triage_panel_shows_null_cost_as_not_measured(c001):
    prediction = json.loads((c001 / "prediction.json").read_text(encoding="utf-8"))
    assert prediction["cost"]["worker_compute_s"] is None  # replay: not fresh cost
    html = page(c001.parent, c001.name)
    assert "How Witness got here" in html and "no_model_triage" in html
    assert "Worker compute</th><td><span class=\"nm\">not measured</span>" in html
    assert "Route" in html and "infra-v1</code> did not fire" in html


def test_a_folder_with_only_triage_json_is_listed(tmp_path):
    # The infra-rule route writes no audit log and no runs.
    folder = tmp_path / "20261208T000000Z-infra000"
    folder.mkdir()
    (folder / "triage.json").write_text('{"route": "infra_rule"}', encoding="utf-8")
    assert [f.name for f in list_folders(tmp_path)] == [folder.name]


def test_the_diff_page_links_back_to_its_investigation(runs):
    from webui.tools import diff_page
    inv = load(runs / REGRESSION)
    html = diff_page(inv, "a" * 40, "+x", None)
    assert f'href="/investigation/{REGRESSION}/"' in html and 'href="../../"' not in html


def test_triage_argv_keeps_models_off_by_default(tmp_path):
    argv = actions.triage_argv(tmp_path / "r.json", tmp_path, tmp_path, actions.Options())
    assert argv[1:4] == ["-m", "witness.agent", "triage"]
    assert argv[argv.index("--llm") + 1] == "none" and argv[argv.index("--rerank") + 1] == "none"
