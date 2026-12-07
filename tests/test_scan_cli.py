"""`python -m witness scan` wiring, with a MOCK target, MOCK JUnit XML and a MOCK
runner: no network, no clone, no install. Only the identity collection test
runs a real (local, tiny) pytest collection."""

import json
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import pytest

from witness import cli
from witness.ingestion import junit
from witness.scan import identity
from witness.scan.identity import Collection, junit_name, map_identities, parse_collect_output
from witness.scan.models import ScanError, Target
from witness.schemas import FailureSignature, RunResult

ROOT = Path(__file__).parents[1]
RED, GREEN = "a" * 40, "b" * 40
STAMP = "2026-12-01T10:00:00+00:00"
DNS = "socket.gaierror: [Errno -3] Temporary failure in name resolution"


def junit_xml(cases):
    """MOCK pytest JUnit XML. cases: (classname, name, message or None)."""
    rows = []
    for classname, name, message in cases:
        body = "" if message is None else (
            f'<failure message="{escape(message, {chr(34): "&quot;"})}">'
            f"E   {escape(message)}</failure>")
        rows.append(f'<testcase classname="{classname}" name="{name}" time="0.01">'
                    f"{body}</testcase>")
    return ('<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
            f'<testsuite name="pytest" timestamp="{STAMP}" hostname="MOCK-HOST">'
            + "".join(rows) + "</testsuite></testsuites>")


class Mock:
    """Records what the scan asked for; every collaborator is a MOCK."""

    def __init__(self, tmp_path, cases, node_ids, outcome=None, green="failed"):
        self.cases, self.node_ids = cases, node_ids
        self.outcome = outcome or (lambda test_id, n: "failed" if n <= 2 else "passed")
        self.green = green
        self.prepared: dict = {}
        self.runs: list[tuple[str, str, str]] = []
        self.repo_dir = tmp_path / "MOCK-repo"
        self.repo_dir.mkdir(exist_ok=True)
        for node_id in node_ids:  # mapping only accepts ids whose file is in the checkout
            file = self.repo_dir / node_id.partition("::")[0]
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("# MOCK\n", encoding="utf-8")

    def prepare_target(self, repo, ref, out_dir, *, install_cmd=None, last_good=None):
        self.prepared = {"repo": repo, "ref": ref, "install_cmd": install_cmd,
                         "last_good": last_good}
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        return Target(repo, RED, GREEN if last_good else None, self.repo_dir,
                      Path(sys.executable), Path(out_dir) / "install.log")

    def run_tests(self, target, out_dir, *, tests=None):
        path = Path(out_dir) / "junit.xml"
        path.write_text(junit_xml(self.cases), encoding="utf-8")
        return path

    def collect(self, target, out_dir, tests=None):
        return Collection(list(self.node_ids), 0, "MOCK collect")

    def real_runner(self, *, repo_dir, python, failure_id, test_id, timeout_s):
        message = next(m for c, n, m in self.cases if (c, n) == junit_name(test_id))
        error_type, _, text = message.partition(": ")
        counts: dict[str, int] = {}

        def run(setting, attempt, commit):
            counts[commit] = counts.get(commit, 0) + 1
            self.runs.append((test_id, setting.axis, commit))
            outcome = (self.green if commit == GREEN
                       else self.outcome(test_id, counts[commit]))
            failed = outcome == "failed"
            return RunResult(
                run_id=f"MOCK-{len(self.runs)}", failure_id=failure_id, commit=commit,
                test_id=test_id, axis=setting.axis, attempt=attempt, seed=setting.seed,
                workers=setting.workers, env=setting.env, outcome=outcome,
                exit_status=1 if failed else 0, duration_s=0.0, output_tail="[MOCK]",
                failure_signature=FailureSignature(error_type=error_type, message=text)
                if failed else None)

        return run


@pytest.fixture
def mock(tmp_path, monkeypatch):
    def install(cases, node_ids, **kw):
        m = Mock(tmp_path, cases, node_ids, **kw)
        monkeypatch.setattr(cli, "prepare_target", m.prepare_target)
        monkeypatch.setattr(cli, "run_tests", m.run_tests)
        monkeypatch.setattr(cli, "collect_node_ids", m.collect)
        monkeypatch.setattr(cli, "real_runner", m.real_runner)
        return m
    return install


def scan(tmp_path, *extra):
    out = tmp_path / "scan-out"
    code = cli.main(["scan", "--repo", "MOCK/repo", "--ref", "main", "--out", str(out),
                     "--rules", str(ROOT / "rules.yaml"), *extra])
    return code, out


def read(out, name):
    return json.loads((out / name).read_text(encoding="utf-8"))


ONE_FAIL = [("tests.test_a", "test_one", "AssertionError: MOCK boom"),
            ("tests.test_a", "test_ok", None)]
ONE_IDS = ["tests/test_a.py::test_one", "tests/test_a.py::test_ok"]


def test_happy_path_copies_the_verdict_and_records_the_mapping(tmp_path, mock, capsys):
    m = mock(ONE_FAIL, ONE_IDS)
    code, out = scan(tmp_path, "--last-good", "v1.0", "--install", "pip install -e '.[dev]'")
    assert code == 0
    assert m.prepared["install_cmd"] == ["pip", "install", "-e", ".[dev]"]
    assert m.prepared["last_good"] == "v1.0"
    [row] = read(out, "summary.json")["results"]
    triage_json = json.loads(
        (out / row["run_dir"] / "triage.json").read_text(encoding="utf-8"))
    assert row["test_id"] == "tests/test_a.py::test_one"
    assert row["verdict"] == triage_json["verdict"]["verdict"] == "flake"
    assert row["action"] == triage_json["verdict"]["action"]
    assert row["error"] is None and row["axis_counts"]
    assert triage_json["method"] == "no_model_triage"
    assert triage_json["record"]["last_green_commit"] == GREEN
    assert any(commit == GREEN for _, _, commit in m.runs)
    details = read(out, "scan-details.json")
    [mapping] = details["identity_mapping"]
    assert mapping["node_id"] == "tests/test_a.py::test_one"
    assert mapping["evidence"] == f"matched pytest --collect-only at {RED}"
    assert details["tests"][0]["infra"]["signal"] is False
    assert (out / "summary.md").is_file()
    assert "D47" not in capsys.readouterr().err


def test_no_failing_tests_exits_0_with_a_clear_summary(tmp_path, mock, capsys):
    mock([("tests.test_a", "test_ok", None)], ["tests/test_a.py::test_ok"])
    code, out = scan(tmp_path, "--last-good", "v1.0")
    assert code == 0
    assert "No failing tests" in (out / "summary.md").read_text(encoding="utf-8")
    assert read(out, "summary.json")["results"] == []
    assert "no failing tests" in capsys.readouterr().err


def test_install_failure_exits_4_and_shows_the_log_tail(tmp_path, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise ScanError("install-test-extra failed (exit 1); log: install.log\n"
                        "ERROR: MOCK no matching distribution")
    monkeypatch.setattr(cli, "prepare_target", broken)
    code, out = scan(tmp_path, "--last-good", "v1.0")
    assert code == 4
    err = capsys.readouterr().err
    assert "could not prepare MOCK/repo at main" in err
    assert "MOCK no matching distribution" in err
    assert not (out / "summary.md").exists()


def test_requested_test_not_found_exits_6(tmp_path, mock, capsys):
    mock(ONE_FAIL, ONE_IDS)
    code, out = scan(tmp_path, "--last-good", "v1.0",
                     "--test", "tests/test_a.py::test_one",
                     "--test", "tests/test_a.py::test_missing")
    assert code == 6
    err = capsys.readouterr().err
    assert "tests/test_a.py::test_missing" in err and "test_one," not in err
    assert not (out / "summary.md").exists()


def test_max_failures_caps_triage_and_lists_the_rest(tmp_path, mock):
    cases = [("tests.test_a", f"test_{i}", f"AssertionError: MOCK boom {i}") for i in range(3)]
    m = mock(cases, [f"tests/test_a.py::test_{i}" for i in range(3)])
    code, out = scan(tmp_path, "--last-good", "v1.0", "--max-failures", "1")
    assert code == 0
    assert {t for t, _, _ in m.runs} == {"tests/test_a.py::test_0"}
    rows = read(out, "summary.json")["results"]
    assert [r["verdict"] is not None for r in rows] == [True, False, False]
    assert all("over --max-failures 1" in r["error"] for r in rows[1:])


def test_without_last_good_the_d47_note_is_shown_and_no_flake(tmp_path, mock, capsys):
    m = mock(ONE_FAIL, ONE_IDS)
    code, out = scan(tmp_path)
    assert code == 0
    assert capsys.readouterr().err.count("flake cannot be concluded") == 1
    assert "D47" in (out / "summary.md").read_text(encoding="utf-8")
    assert m.prepared["last_good"] is None
    [row] = read(out, "summary.json")["results"]
    assert row["verdict"] != "flake"
    assert read(out, "summary.json")["last_good"] is None


def test_same_dns_error_in_four_tests_fires_the_infra_rule(tmp_path, mock, capsys):
    cases = [("tests.test_net", f"test_{i}", DNS) for i in range(4)]
    m = mock(cases, [f"tests/test_net.py::test_{i}" for i in range(4)])
    code, out = scan(tmp_path, "--last-good", "v1.0", "--max-failures", "4")
    assert code == 0
    assert m.runs == []  # infra answers with zero reruns
    rows = read(out, "summary.json")["results"]
    assert [r["verdict"] for r in rows] == ["infra"] * 4
    first = read(out, "scan-details.json")["tests"][0]["infra"]
    assert first["signal"] is True
    assert first["corroborating_test_ids"] == [
        "tests/test_net.py::test_1", "tests/test_net.py::test_2", "tests/test_net.py::test_3"]
    assert "infra rule fired; corroborated by" in capsys.readouterr().out


def test_different_assertion_errors_do_not_fire_the_infra_rule(tmp_path, mock):
    cases = [("tests.test_a", f"test_{i}", f"AssertionError: MOCK {i} != {i + 1}")
             for i in range(4)]
    m = mock(cases, [f"tests/test_a.py::test_{i}" for i in range(4)])
    code, out = scan(tmp_path, "--last-good", "v1.0", "--max-failures", "4")
    assert code == 0
    assert {t for t, _, _ in m.runs} == {f"tests/test_a.py::test_{i}" for i in range(4)}
    tests = read(out, "scan-details.json")["tests"]
    assert all(t["infra"]["signal"] is False for t in tests)
    assert "infra" not in [r["verdict"] for r in read(out, "summary.json")["results"]]


def test_an_unmapped_identity_is_an_error_listing_candidates(tmp_path, mock):
    m = mock(ONE_FAIL, ["tests/test_a.py::test_one", "tests/test_a/py::test_one"])
    code, out = scan(tmp_path, "--last-good", "v1.0")
    assert code == 7 and m.runs == []
    [row] = read(out, "summary.json")["results"]
    assert row["verdict"] is None
    assert "2 matching pytest node id(s)" in row["error"]
    assert "tests/test_a.py::test_one" in row["error"]


@pytest.mark.parametrize("repo", ["./local-folder", "git@github.com:a/b.git"])
def test_scan_refuses_a_repo_that_is_not_a_github_slug(tmp_path, repo, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["scan", "--repo", repo, "--ref", "main", "--out", str(tmp_path / "o")])
    assert stop.value.code == 2
    assert "local folders are not supported" in capsys.readouterr().err


# ---- identity mapping --------------------------------------------------------------


@pytest.mark.parametrize(("node_id", "expected"), [
    ("tests/test_x.py::test_a", ("tests.test_x", "test_a")),
    ("tests/test_x.py::test_p[1-a::b]", ("tests.test_x", "test_p[1-a::b]")),
    ("tests/test_x.py::TestOuter::TestInner::test_c",
     ("tests.test_x.TestOuter.TestInner", "test_c")),
    ("test_top.py::test_t", ("test_top", "test_t")),
])
def test_junit_name_follows_pytest(node_id, expected):
    assert junit_name(node_id) == expected


MOCK_COLLECT = """\
tests/test_x.py::test_a
tests/test_x.py::test_p[1-a]
tests/test_x.py::test_p[2-b]
tests/test_x.py::TestOuter::TestInner::test_c
ERROR tests/test_broken.py::x - ImportError

4 tests collected, 1 error in 0.01s
"""


def records(cases):
    return junit.read_report(junit_xml(cases).encode(), repository="MOCK/repo",
                             artifact_uri="junit.xml", commit=RED)


def test_collect_output_maps_parametrized_and_nested_tests(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("# MOCK\n", encoding="utf-8")
    ids = parse_collect_output(MOCK_COLLECT)
    assert ids == ["tests/test_x.py::test_a", "tests/test_x.py::test_p[1-a]",
                   "tests/test_x.py::test_p[2-b]",
                   "tests/test_x.py::TestOuter::TestInner::test_c"]
    found = map_identities(records([
        ("tests.test_x", "test_p[2-b]", "AssertionError: MOCK"),
        ("tests.test_x.TestOuter.TestInner", "test_c", "AssertionError: MOCK"),
        ("tests.test_x", "test_gone", "AssertionError: MOCK"),
    ]), Collection(ids, 1, "MOCK"), tmp_path, RED)
    assert sorted(m.node_id for m in found.mappings.values()) == [
        "tests/test_x.py::TestOuter::TestInner::test_c", "tests/test_x.py::test_p[2-b]"]
    assert [r["problem"] is None for r in found.rows] == [True, True, False]
    assert "no matching pytest node id" in found.rows[2]["problem"]


def test_failed_collection_falls_back_to_the_file_check(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("# MOCK\n", encoding="utf-8")
    found = map_identities(records([("tests.test_x.TestK", "test_b", "AssertionError: MOCK")]),
                           Collection(None, 2, "MOCK collect failed"), tmp_path, RED)
    [mapping] = found.mappings.values()
    assert mapping.node_id == "tests/test_x.py::TestK::test_b"
    assert "collection failed" in mapping.evidence and RED in mapping.evidence
    assert found.rows[0]["source"] == "file_exists"


def test_real_collection_of_a_tiny_mock_repo(tmp_path):
    repo = tmp_path / "MOCK-tiny"
    (repo / "tests").mkdir(parents=True)
    (repo / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (repo / "tests" / "test_x.py").write_text(
        "import pytest\n\n\n@pytest.mark.parametrize('n', [1, 2])\ndef test_p(n):\n    pass\n\n\n"
        "class TestOuter:\n    class TestInner:\n        def test_c(self):\n            pass\n",
        encoding="utf-8")
    target = Target("MOCK/repo", RED, None, repo, Path(sys.executable), tmp_path / "log")
    got = identity.collect_node_ids(target, tmp_path)
    assert got.node_ids == ["tests/test_x.py::test_p[1]", "tests/test_x.py::test_p[2]",
                            "tests/test_x.py::TestOuter::TestInner::test_c"]
    assert (tmp_path / "collect.log").is_file()


def test_a_prefixed_collected_id_is_never_mapped_and_is_listed(tmp_path):
    # Risk: a node id relative to an outer rootdir (scan-out/repo/...) is accepted and
    # only fails later inside triage, without saying why.
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("# MOCK\n", encoding="utf-8")
    prefixed = "scan-out/repo/tests/test_x.py::Tester::test_a"
    found = map_identities(records([("scan-out.repo.tests.test_x.Tester", "test_a",
                                     "AssertionError: MOCK")]),
                           Collection([prefixed], 1, "MOCK"), tmp_path, RED)
    assert found.mappings == {}
    [row] = found.rows
    assert row["candidates"] == [] and row["not_in_checkout"] == [prefixed]
    assert "not in the checkout" in row["problem"] and prefixed in row["problem"]


def test_out_inside_a_git_repo_warns_but_scans(tmp_path, mock, capsys):
    (tmp_path / ".git").mkdir()  # MOCK: tmp_path stands for an enclosing repository
    mock(ONE_FAIL, ONE_IDS)
    code, _ = scan(tmp_path, "--last-good", "v1.0")
    assert code == 0
    err = capsys.readouterr().err
    assert "warning: --out" in err and f"inside the git repository {tmp_path.resolve()}" in err


def test_out_outside_any_git_repo_does_not_warn(tmp_path, mock, capsys, monkeypatch):
    monkeypatch.setattr(cli, "_enclosing_git_repo", lambda path: None)
    mock(ONE_FAIL, ONE_IDS)
    scan(tmp_path, "--last-good", "v1.0")
    assert "warning: --out" not in capsys.readouterr().err


def test_failing_tests_none_triaged_exit_7_and_still_write_the_summary(tmp_path, mock, capsys,
                                                                       monkeypatch):
    # Risk: the CI job stays green although nothing was triaged (run 47865238967).
    mock(ONE_FAIL, ONE_IDS)

    def broken_runner(**kwargs):
        raise ValueError("MOCK no such test file inside the repo")

    monkeypatch.setattr(cli, "real_runner", broken_runner)
    code, out = scan(tmp_path, "--last-good", "v1.0")
    assert code == 7
    assert (out / "summary.md").is_file() and (out / "scan-details.json").is_file()
    [row] = read(out, "summary.json")["results"]
    assert row["verdict"] is None and "triage failed" in row["error"]
    assert "none could be triaged" in capsys.readouterr().err
