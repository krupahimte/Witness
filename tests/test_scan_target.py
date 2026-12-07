"""witness/scan/target.py: clone, resolve, install and run a scan target.

Git and pytest run for real on a MOCK local repo built in tmp_path. Creating
the venv and every pip install are MOCKED (they would need the network); the
MOCK still sends each command through the real allowlist check first. No
network, no SIE.
"""

import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from witness.guard.allowlist import require_allowed
from witness.harness import process
from witness.harness.process import ProcessResult
from witness.scan import ScanError, Target
from witness.scan import target as scan_target
from witness.scan.target import clone_source, prepare_target, run_tests, venv_python

PASSING = "def test_ok():\n    assert True\n"
FAILING = "def test_bad():\n    assert 1 == 2, 'MOCK failure'\n"
LEAK = ("import os\n\n\ndef test_no_secrets():\n"
        "    assert 'SIE_API_KEY' not in os.environ and 'GITHUB_TOKEN' not in os.environ\n")


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()


def commit(repo: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=MOCK", "-c", "user.email=mock@example.invalid",
        "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def mock_repo(tmp_path):
    """MOCK repo: good -> bad on main, plus a side commit that is not on main."""
    repo = tmp_path / "src"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    shas = {"good": commit(repo, {"tests/test_a.py": PASSING, "requirements.txt": "",
                                  "requirements-dev.txt": ""}, "MOCK good")}
    git(repo, "switch", "-q", "-c", "side")
    shas["side"] = commit(repo, {"side.txt": "x"}, "MOCK side")
    git(repo, "switch", "-q", "main")
    shas["bad"] = commit(repo, {"tests/test_b.py": FAILING, "tests/test_leak.py": LEAK},
                         "MOCK bad")
    return repo, shas


class MockInstall:
    """MOCK for venv creation and pip: allowlist checked, nothing downloaded."""

    def __init__(self, monkeypatch, fail_on=(), output=""):
        self.calls: list[list[str]] = []
        self.fail_on, self.output = fail_on, output
        real = process.run_process

        def fake(argv, cwd, env, timeout_s, log, extra_rules=()):
            if "venv" not in argv and "pip" not in argv and "pip" not in Path(argv[0]).name:
                return real(argv, cwd, env, timeout_s, log, extra_rules)
            require_allowed(argv, extra_rules)  # the real check, before the MOCK
            self.calls.append(list(argv))
            if "venv" in argv:
                python = venv_python(Path(argv[-1]))
                python.parent.mkdir(parents=True)
                python.write_text("MOCK python", encoding="utf-8")
                (python.parent / ("pip.exe" if os.name == "nt" else "pip")).write_text(
                    "MOCK pip", encoding="utf-8")
            failed = any(word in argv for word in self.fail_on)
            log.write_text(f"MOCK pip output {self.output}", encoding="utf-8")
            return ProcessResult(1 if failed else 0, False, 0.0, "MOCK")

        monkeypatch.setattr(scan_target, "run_process", fake)

    def pip_args(self) -> list[list[str]]:
        return [c[c.index("install") + 1:] for c in self.calls if "install" in c]


# ---- prepare_target ---------------------------------------------------------------


def test_prepare_resolves_refs_checks_out_ref_and_logs_every_step(tmp_path, mock_repo,
                                                                  monkeypatch):
    # Risk: tests run at the wrong commit, or the last good sha is not the one given.
    repo, shas = mock_repo
    MockInstall(monkeypatch)
    t = prepare_target(str(repo), "main", tmp_path / "out", last_good=shas["good"][:10])
    assert (t.ref_sha, t.last_good_sha) == (shas["bad"], shas["good"])
    assert git(t.repo_dir, "rev-parse", "HEAD") == shas["bad"]
    assert t.python == venv_python(tmp_path / "out" / "venv") and t.python.exists()
    log = t.install_log.read_text(encoding="utf-8")
    for step in ("clone", "resolve-ref", "resolve-last-good", "is-ancestor", "checkout",
                 "venv", "install-test-tools"):
        assert f"[{step}: exit" in log


@pytest.mark.parametrize("last_good,words", [("side", "not an ancestor"),
                                              ("bad", "same commit")])
def test_last_good_must_be_an_earlier_ancestor(tmp_path, mock_repo, monkeypatch, last_good,
                                               words):
    # Risk: a control run on an unrelated or the same commit "proves" a flake (D47).
    repo, shas = mock_repo
    mock = MockInstall(monkeypatch)
    with pytest.raises(ScanError, match=words):
        prepare_target(str(repo), shas["bad"], tmp_path / "out", last_good=shas[last_good])
    assert mock.calls == []  # nothing installed for a scan that cannot be valid


def test_unknown_ref_raises_scan_error(tmp_path, mock_repo, monkeypatch):
    # Risk: a typo in --ref scans some other commit instead of failing.
    repo, _ = mock_repo
    MockInstall(monkeypatch)
    with pytest.raises(ScanError, match="ref 'no-such-branch' was not found"):
        prepare_target(str(repo), "no-such-branch", tmp_path / "out")
    with pytest.raises(ScanError, match="not a valid ref"):
        prepare_target(str(repo), "--upload-pack=evil", tmp_path / "out2")


def test_repository_forms_and_unsafe_sources(tmp_path):
    # Risk: some git transports (ext::, ssh) run programs, and options pass as a repo.
    assert clone_source("spulec/freezegun") == "https://github.com/spulec/freezegun.git"
    assert clone_source("https://github.com/spulec/freezegun/") == \
        "https://github.com/spulec/freezegun"
    assert clone_source(str(tmp_path)) == str(tmp_path.resolve())
    for bad in ("ext::sh -c touch% /tmp/x", "git@github.com:a/b.git", "file:///etc",
                "--upload-pack=x", "http://github.com/a/b", "a/../b", "ssh://host/a"):
        with pytest.raises(ScanError):
            clone_source(bad)


def test_venv_uses_uv_when_available_and_both_forms_pass_the_allowlist(tmp_path, monkeypatch):
    # Risk: a Debian/Ubuntu Python without ensurepip cannot make the target's venv.
    monkeypatch.setattr(scan_target.shutil, "which", lambda name: "/opt/uv/bin/uv")
    with_uv = scan_target.venv_command(tmp_path / "venv")
    assert with_uv[:4] == ["/opt/uv/bin/uv", "venv", "--seed", "--quiet"]
    monkeypatch.setattr(scan_target.shutil, "which", lambda name: None)
    without = scan_target.venv_command(tmp_path / "venv")
    assert without[1:3] == ["-m", "venv"]
    windows = [r"C:\uv\uv.EXE", *with_uv[1:]]  # shutil.which keeps PATHEXT's case
    for argv in (with_uv, without, windows):
        require_allowed(argv, scan_target.RULES)


def test_default_install_tries_test_extra_then_project_and_requirements(tmp_path, mock_repo,
                                                                       monkeypatch):
    # Risk: a repo without a `test` extra is scanned with its test deps missing.
    repo, _ = mock_repo
    commit(repo, {"pyproject.toml": "[project]\nname = 'mock'\n"}, "MOCK project")
    mock = MockInstall(monkeypatch, fail_on=(".[test]",))
    prepare_target(str(repo), "main", tmp_path / "out")
    assert mock.pip_args() == [["-e", ".[test]"], ["-e", "."], ["-r", "requirements-dev.txt"],
                               ["-r", "requirements.txt"], list(scan_target.TEST_TOOLS)]

    no_extra = MockInstall(monkeypatch, output=scan_target.NO_TEST_EXTRA)  # pip warns only
    prepare_target(str(repo), "main", tmp_path / "out2")
    assert no_extra.pip_args() == [["-e", ".[test]"], ["-r", "requirements-dev.txt"],
                                   ["-r", "requirements.txt"], list(scan_target.TEST_TOOLS)]


def test_repo_without_project_file_installs_only_requirements(tmp_path, mock_repo, monkeypatch):
    # Risk: a plain requirements.txt repo fails the scan on `pip install -e .`.
    repo, _ = mock_repo
    mock = MockInstall(monkeypatch)
    prepare_target(str(repo), "main", tmp_path / "out")
    assert mock.pip_args() == [["-r", "requirements-dev.txt"], ["-r", "requirements.txt"],
                               list(scan_target.TEST_TOOLS)]


def test_install_command_runs_in_the_target_venv_and_never_through_a_shell(tmp_path, mock_repo,
                                                                          monkeypatch):
    # Risk: --install runs Witness's pip, or a shell gets round the allowlist.
    repo, _ = mock_repo
    mock = MockInstall(monkeypatch)
    prepare_target(str(repo), "main", tmp_path / "out", install_cmd=["pip", "install", "-e", "."])
    user = mock.calls[1]
    assert Path(user[0]).parent == venv_python(tmp_path / "out" / "venv").parent
    assert user[1:] == ["install", "-e", "."]

    for argv in (["bash", "-c", "pip install ."], ["rm", "-rf", "."],
                 ["python", "-c", "print(1)"]):
        out = tmp_path / f"denied-{argv[0]}"
        with pytest.raises(ScanError, match="denied"):
            prepare_target(str(repo), "main", out, install_cmd=argv)
        assert "MOCK python" not in (out / "install.log").read_text(encoding="utf-8")


def test_install_failure_raises_with_the_log_tail(tmp_path, mock_repo, monkeypatch):
    # Risk: a failed install is reported without saying what failed.
    repo, _ = mock_repo
    MockInstall(monkeypatch, fail_on=("pytest",), output="MOCK resolver error")
    with pytest.raises(ScanError) as failed:
        prepare_target(str(repo), "main", tmp_path / "out")
    message = str(failed.value)
    assert "install-test-tools failed (exit 1)" in message
    assert "MOCK resolver error" in message and "install.log" in message


def test_a_used_scan_folder_is_refused(tmp_path, mock_repo, monkeypatch):
    # Risk: two scans mix their checkouts and logs.
    repo, _ = mock_repo
    MockInstall(monkeypatch)
    prepare_target(str(repo), "main", tmp_path / "out")
    with pytest.raises(ScanError, match="already holds a scan"):
        prepare_target(str(repo), "main", tmp_path / "out")


# ---- run_tests (real pytest, Witness's own Python standing in for the target's) -----


def checked_out(tmp_path: Path, repo: Path) -> Target:
    tree = tmp_path / "tree"
    git(tmp_path, "clone", "-q", str(repo), str(tree))
    return Target(str(repo), git(tree, "rev-parse", "HEAD"), None, tree,
                  Path(sys.executable), tmp_path / "install.log")


def junit_counts(path: Path) -> tuple[int, int]:
    suite = ET.parse(path).getroot()
    suite = suite if suite.tag == "testsuite" else suite[0]
    return int(suite.get("tests")), int(suite.get("failures"))


def test_failing_tests_return_junit_and_never_raise(tmp_path, mock_repo, monkeypatch):
    # Risk: a red suite is treated as a crash, or secrets reach the target's tests.
    repo, _ = mock_repo
    monkeypatch.setenv("SIE_API_KEY", "MOCK-not-a-key")
    monkeypatch.setenv("GITHUB_TOKEN", "MOCK-not-a-token")
    t = checked_out(tmp_path, repo)
    junit = run_tests(t, tmp_path / "scan")
    assert junit == (tmp_path / "scan" / "junit.xml").resolve()
    assert junit_counts(junit) == (3, 1)  # only test_bad fails; test_no_secrets passes
    one = run_tests(t, tmp_path / "scan", tests=["tests/test_b.py::test_bad"])
    assert junit_counts(one) == (1, 1)


def test_no_junit_raises_and_a_stale_report_is_never_returned(tmp_path, mock_repo):
    # Risk: an old junit.xml makes a crashed run look like a finished one.
    repo, _ = mock_repo
    t = checked_out(tmp_path, repo)
    scan = tmp_path / "scan"
    scan.mkdir()
    (scan / "junit.xml").write_text("<testsuite tests='9'/>", encoding="utf-8")
    broken = Target(t.repo, t.ref_sha, None, t.repo_dir, tmp_path / "nope" / "python",
                    t.install_log)
    with pytest.raises(ScanError, match="no JUnit XML"):
        run_tests(broken, scan)
    assert not (scan / "junit.xml").exists()


def test_test_ids_cannot_be_options(tmp_path, mock_repo):
    # Risk: a --test value becomes a pytest option (for example a plugin or rootdir).
    repo, _ = mock_repo
    t = checked_out(tmp_path, repo)
    for bad in ("--rootdir=/", "-p", "tests/test_a.py; rm -rf ."):
        with pytest.raises(ScanError):
            run_tests(t, tmp_path / "scan", tests=[bad])
