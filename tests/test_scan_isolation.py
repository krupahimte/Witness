"""Risk: a pytest config above the scan checkout (Witness's own pyproject.toml
when CI scans into the Witness workspace) becomes the target's rootdir and
config, so node ids get a prefix like `scan-out/repo/` and outer options apply.

Real git and real pytest (Witness's own Python standing in for the target's) on
MOCK repos built in tmp_path. The --config-file guard uses MOCK help text.
No network, no SIE.
"""

import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from witness.guard.allowlist import require_allowed
from witness.harness.process import ProcessResult
from witness.scan import ScanError, Target
from witness.scan import target as scan_target
from witness.scan.identity import collect_node_ids
from witness.scan.target import (
    EMPTY_CONFIG,
    pytest_isolation_args,
    pytest_version,
    repo_pytest_config,
    require_config_file_option,
    run_tests,
)

TEST_FILE = ("class Tester:\n    def test_ok(self):\n        pass\n\n"
             "    def test_bad(self):\n        assert 1 == 2, 'MOCK failure'\n")
OUTER_PYPROJECT = ('[tool.pytest.ini_options]\n'
                   'addopts = "--MOCK-outer-config-was-used"\npythonpath = ["."]\n')
BOOM = "raise RuntimeError('MOCK outer conftest.py was loaded')\n"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


@pytest.fixture
def nested(tmp_path):
    """MOCK source repo without any pytest config, cloned into scan-out/repo
    inside an outer git repo whose pyproject.toml has [tool.pytest.ini_options]."""
    source = tmp_path / "MOCK-source"
    (source / "tests").mkdir(parents=True)
    (source / "setup.py").write_text("# MOCK\n", encoding="utf-8")
    (source / "tests" / "test_x.py").write_text(TEST_FILE, encoding="utf-8")
    git(source, "init", "-q", "-b", "main")
    git(source, "add", "-A")
    git(source, "-c", "user.name=MOCK", "-c", "user.email=mock@example.invalid",
        "commit", "-q", "-m", "MOCK")
    outer = tmp_path / "MOCK-outer"
    out = outer / "scan-out"
    out.mkdir(parents=True)
    git(outer, "init", "-q")
    (outer / "pyproject.toml").write_text(OUTER_PYPROJECT, encoding="utf-8")
    (outer / "conftest.py").write_text(BOOM, encoding="utf-8")
    (out / "conftest.py").write_text(BOOM, encoding="utf-8")
    repo = out / "repo"
    git(out, "clone", "-q", str(source), str(repo))
    target = Target("MOCK/repo", git(repo, "rev-parse", "HEAD"), None, repo,
                    Path(sys.executable), out / "install.log")
    return target, out


def test_nested_checkout_gets_ids_relative_to_itself_and_ignores_the_outer_config(nested):
    target, out = nested
    junit = run_tests(target, out)
    log = (out / "pytest.log").read_text(encoding="utf-8")
    assert "MOCK-outer-config-was-used" not in log and "MOCK outer conftest" not in log
    assert f"rootdir: {target.repo_dir.resolve()}" in log
    names = sorted((c.get("classname"), c.get("name")) for c in ET.parse(junit).iter("testcase"))
    assert names == [("tests.test_x.Tester", "test_bad"), ("tests.test_x.Tester", "test_ok")]

    found = collect_node_ids(target, out)
    assert found.node_ids == ["tests/test_x.py::Tester::test_ok",
                              "tests/test_x.py::Tester::test_bad"]
    assert (out / EMPTY_CONFIG).read_text(encoding="utf-8") == "[pytest]\n"


def test_without_the_pinning_the_outer_config_would_be_used(nested):
    # Guards the test above: this MOCK layout really does leak without the options.
    target, out = nested
    done = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q",
                           "-p", "no:randomly", "-p", "no:cacheprovider"],
                          cwd=target.repo_dir, capture_output=True, text=True)
    output = done.stdout + done.stderr
    assert done.returncode != 0
    assert "MOCK outer conftest.py was loaded" in output or "MOCK-outer-config-was-used" in output


@pytest.mark.parametrize(("files", "expected"), [
    ({}, None),
    ({"pyproject.toml": "[project]\nname = 'mock'\n"}, None),
    ({"pyproject.toml": "[tool.pytest.ini_options]\naddopts = ''\n"}, "pyproject.toml"),
    ({"pyproject.toml": "[tool.pytest]\naddopts = []\n"}, "pyproject.toml"),
    ({"pyproject.toml": "[tool.pytest\n"}, "pyproject.toml"),  # broken: pytest reports it
    ({"setup.cfg": "[metadata]\nname = mock\n"}, None),
    ({"setup.cfg": "[tool:pytest]\n"}, "setup.cfg"),
    ({"tox.ini": "[tox]\n"}, None),
    ({"tox.ini": "[pytest]\n", "setup.cfg": "[tool:pytest]\n"}, "tox.ini"),
    ({"pytest.ini": "", "pyproject.toml": "[tool.pytest.ini_options]\n"}, "pytest.ini"),
    ({"pytest.toml": "", "pytest.ini": "[pytest]\n"}, "pytest.toml"),
])
def test_the_repos_own_config_is_chosen_in_pytests_order(tmp_path, files, expected):
    repo = tmp_path / "MOCK-repo"
    repo.mkdir()
    for name, text in files.items():
        (repo / name).write_text(text, encoding="utf-8")
    assert repo_pytest_config(repo) == (None if expected is None else repo / expected)
    args = pytest_isolation_args(repo, tmp_path / "work")
    config = repo / expected if expected else (tmp_path / "work" / EMPTY_CONFIG).resolve()
    assert args == [f"--rootdir={repo.resolve()}", f"--config-file={config.resolve()}",
                    f"--confcutdir={repo.resolve()}"]


def test_a_repo_config_is_used_as_the_config(tmp_path):
    repo = tmp_path / "MOCK-repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_x.py").write_text(TEST_FILE, encoding="utf-8")
    (repo / "setup.cfg").write_text("[tool:pytest]\naddopts = -k test_ok\n", encoding="utf-8")
    target = Target("MOCK/repo", "a" * 40, None, repo, Path(sys.executable), tmp_path / "log")
    assert collect_node_ids(target, tmp_path).node_ids == ["tests/test_x.py::Tester::test_ok"]
    assert not (tmp_path / EMPTY_CONFIG).exists()


# ---- the --config-file guard (MOCK pytest help text) ---------------------------------


class MockPytest:
    def __init__(self, monkeypatch, help_text, version_text, help_status=0):
        self.calls: list[list[str]] = []

        def fake(argv, cwd, env, timeout_s, log, extra_rules=()):
            require_allowed(argv, extra_rules)  # the real check, before the MOCK
            self.calls.append(list(argv))
            is_help = argv[-1] == "--help"
            log.write_text(help_text if is_help else version_text, encoding="utf-8")
            return ProcessResult(help_status if is_help else 0, False, 0.0, "MOCK")

        monkeypatch.setattr(scan_target, "run_process", fake)


def test_old_pytest_without_config_file_fails_naming_its_version(tmp_path, monkeypatch):
    mock = MockPytest(monkeypatch, "MOCK help\n  -c file   load configuration from `file`\n",
                      "This is pytest version 5.4.3, imported from MOCK\n")
    with pytest.raises(ScanError, match=r"pytest \(5\.4\.3\) has no --config-file"):
        require_config_file_option(Path("MOCK/python"), tmp_path, {})
    assert [c[-1] for c in mock.calls] == ["--help", "--version"]


def test_pytest_with_config_file_passes(tmp_path, monkeypatch):
    mock = MockPytest(monkeypatch, "MOCK help\n  -c FILE, --config-file=FILE\n", "pytest 9.2.0")
    require_config_file_option(Path("MOCK/python"), tmp_path, {})
    assert [c[-1] for c in mock.calls] == ["--help"]


def test_help_that_cannot_run_is_left_to_the_test_run(tmp_path, monkeypatch):
    # The isolation options are always passed, so the run itself then fails loudly.
    MockPytest(monkeypatch, "MOCK: No module named pytest", "", help_status=1)
    require_config_file_option(Path("MOCK/python"), tmp_path, {})


@pytest.mark.parametrize(("text", "version"), [
    ("pytest 9.2.0\n", "9.2.0"),
    ("This is pytest version 5.4.3, imported from /x\n", "5.4.3"),
    ("MOCK nothing useful", "version unknown"),
])
def test_pytest_version_reads_old_and_new_output(text, version):
    assert pytest_version(text) == version
