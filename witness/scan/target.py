"""Prepare a scan target and run its tests (Person A, for `witness scan`).

prepare_target clones a repo into the scan folder, resolves `ref` (and an
optional last good commit, which must be an earlier ancestor), checks out
`ref` and installs the repo into its own virtual environment. run_tests runs
the target's pytest once and returns the JUnit XML.

Safety, as in the rest of Witness:
- Every command is an argument list started by harness.process.run_process,
  so it passes the hard allowlist first (D41); no shell is ever used (D45).
  The allow rules below match only the commands this module builds. A
  person's --install command is allowed exactly as given, but the hard
  denials still apply (no shells, no deleters, no `python -c`).
- Git runs with hooks off, no prompts, and only https or local-path sources.
- pytest's rootdir and config are pinned to the checkout (pytest_isolation_args),
  so a pytest config in a folder above the scan (for example Witness's own
  checkout in CI) can never change the target's node ids or options.
- Installing and testing a repo runs its code. The target therefore gets a
  minimal environment: API keys, tokens and Witness's own Python settings are
  withheld. This is not a sandbox; the GitHub Actions runner is.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path

from witness.guard.allowlist import CommandDenied
from witness.harness.process import run_process
from witness.rules import AllowRule
from witness.scan.models import ScanError, Target

GIT_TIMEOUT_S = 600
INSTALL_TIMEOUT_S = 1800
TEST_TIMEOUT_S = 1800
LOG_TAIL_LINES = 20
TEST_TOOLS = ("pytest", "pytest-randomly", "pytest-xdist")
NO_TEST_EXTRA = "does not provide the extra"  # pip's warning for `.[test]`
PROJECT_FILES = ("pyproject.toml", "setup.py", "setup.cfg")
EMPTY_CONFIG = "pytest-empty.ini"  # written to the scan folder when the repo has no config
CONFIG_FILE_OPTION = "--config-file"  # pytest's long form of -c; the allowlist refuses -c
_ALWAYS_CONFIG = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")
_INI_SECTIONS = (("tox.ini", "pytest"), ("setup.cfg", "tool:pytest"))

# Only these environment variables reach the target's install and tests.
INHERITED_ENV = (
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "LANG",
    "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
)

_GIT = ["git", "-c", r"core\.hooksPath=/dev/null"]
_SHA = r"[0-9a-f]{40}"
_ARG = r"[^-\x00\r\n][^\x00\r\n]*"  # anything that is not an option
_PY = r"(.*[/\\])?python(3(\.\d+)*)?(\.exe)?"
_REF = r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}"
_TEST_ID = r"[^-\s][^\x00\r\n]*\.py(::[^\x00\r\n]+)?"
_REQUIREMENTS = r"requirements[A-Za-z0-9._-]*\.txt"

RULES: tuple[AllowRule, ...] = (
    AllowRule(name="scan-clone", argv=[*_GIT, "clone", "--quiet", "--no-checkout", "--",
                                       _ARG, _ARG]),
    AllowRule(name="scan-fetch-commit", argv=[*_GIT, "fetch", "--quiet", "origin", _SHA]),
    AllowRule(name="scan-resolve", argv=[*_GIT, "rev-parse", "--verify", "--quiet",
                                         "--end-of-options", rf"{_REF}\^\{{commit\}}"]),
    AllowRule(name="scan-is-ancestor", argv=[*_GIT, "merge-base", "--is-ancestor", _SHA, _SHA]),
    AllowRule(name="scan-checkout", argv=[*_GIT, "checkout", "--quiet", "--detach", _SHA]),
    AllowRule(name="scan-venv", argv=[_PY, "-m", "venv", _ARG]),
    AllowRule(name="scan-venv-uv", argv=[r"(.*[/\\])?uv(?i:\.exe)?", "venv", "--seed", "--quiet",
                                         "--python", _ARG, _ARG]),
    AllowRule(name="scan-pip-install", argv=[_PY, "-m", "pip", "install"],
              rest=rf"-e|-r|\.|\.\[test\]|{_REQUIREMENTS}|{'|'.join(TEST_TOOLS)}"),
    AllowRule(name="scan-pytest", argv=[_PY, "-m", "pytest", "-p", "no:randomly",
                                        "-p", "no:cacheprovider", r"--junitxml=.+",
                                        r"--rootdir=.+", r"--config-file=.+",
                                        r"--confcutdir=.+"],
              rest=_TEST_ID),
    AllowRule(name="scan-pytest-probe", argv=[_PY, "-m", "pytest", "--help|--version"]),
)

_OWNER_NAME = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
_HTTPS = re.compile(r"https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9._~/-]+")


# ---- helpers -------------------------------------------------------------------


def clone_source(repo: str) -> str:
    """`owner/name`, an https URL or an existing local folder -> what git clones.

    Anything else (ssh, git@, ext::, file://, options) is refused: some git
    transports run programs.
    """
    if repo.startswith("-"):
        raise ScanError(f"not a repository: {repo!r}")
    if Path(repo).is_dir():
        return str(Path(repo).resolve())
    if _OWNER_NAME.fullmatch(repo) and ".." not in repo:
        return f"https://github.com/{repo.removesuffix('.git')}.git"
    if _HTTPS.fullmatch(repo.rstrip("/")) and ".." not in repo:
        return repo.rstrip("/")
    raise ScanError(f"repository must be owner/name, an https URL or a local folder: {repo!r}")


def venv_python(venv: Path) -> Path:
    """Not resolved: a venv's python may be a link, and resolving leaves the venv."""
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def venv_command(venv: Path) -> list[str]:
    """`uv venv --seed` when uv is on PATH (it works where a system Python has no
    ensurepip, as on Debian/Ubuntu); otherwise `python -m venv`. Either way the
    venv uses Witness's own Python version and gets pip."""
    uv = shutil.which("uv")
    if uv:
        return [uv, "venv", "--seed", "--quiet", "--python", sys.executable, str(venv)]
    return [sys.executable, "-m", "venv", str(venv)]


def target_env(venv: Path | None = None) -> dict[str, str]:
    """A minimal environment; with venv, that venv's programs come first on PATH."""
    env = {name: os.environ[name] for name in INHERITED_ENV if name in os.environ}
    env |= {"GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https:file",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1",
            "PYTHONIOENCODING": "utf-8"}
    if venv is not None:
        bin_dir = venv_python(venv).parent
        env["PATH"] = os.pathsep.join([str(bin_dir), env.get("PATH", "")])
        env["VIRTUAL_ENV"] = str(venv)
    return env


def _tail(text: str) -> str:
    return "\n".join(text.splitlines()[-LOG_TAIL_LINES:])


class _Steps:
    """Runs one scan's commands; every step's output is appended to one log."""

    def __init__(self, out_dir: Path, log: Path) -> None:
        self.dir = out_dir / "logs"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log = log
        self.count = 0

    def run(self, step: str, argv: list[str], cwd: Path, env: dict[str, str],
            timeout_s: float, rules: Sequence[AllowRule] = RULES,
            ok: Sequence[int] = (0,)) -> tuple[int | None, str]:
        """Run argv; return (exit status, output). Raises ScanError if it fails."""
        self.count += 1
        step_log = self.dir / f"{self.count:02d}-{step}.log"
        try:
            done = run_process(argv, cwd=cwd, env=env, timeout_s=timeout_s,
                               log=step_log, extra_rules=rules)
        except CommandDenied as denied:
            raise ScanError(f"{step}: {denied}") from denied
        output = (step_log.read_text(encoding="utf-8", errors="replace")
                  if step_log.exists() else done.output_tail)
        status = "timed out" if done.timed_out else f"exit {done.exit_status}"
        with self.log.open("a", encoding="utf-8") as log:
            log.write(f"$ {' '.join(argv)}\n{output}\n[{step}: {status}]\n\n")
        if done.timed_out or done.exit_status not in ok:
            raise ScanError(f"{step} failed ({status}); log: {self.log}\n{_tail(output)}")
        return done.exit_status, output


# ---- pytest isolation ---------------------------------------------------------------


def repo_pytest_config(repo_dir: Path) -> Path | None:
    """The config file pytest 9 would choose in repo_dir itself, or None.

    Same names and order as pytest's own search (CONFIG_LOADERS_BY_NAME):
    pytest.toml, .pytest.toml, pytest.ini, .pytest.ini (always), then
    pyproject.toml with [tool.pytest] or [tool.pytest.ini_options], tox.ini
    with [pytest], setup.cfg with [tool:pytest]. A pyproject.toml that does
    not parse is returned, so pytest reports it instead of it being skipped.
    """
    for name in _ALWAYS_CONFIG:
        if (repo_dir / name).is_file():
            return repo_dir / name
    pyproject = repo_dir / "pyproject.toml"
    if pyproject.is_file():
        try:
            tool = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("tool", {})
        except (tomllib.TOMLDecodeError, UnicodeDecodeError):
            return pyproject
        if isinstance(tool, dict) and isinstance(tool.get("pytest"), dict) and tool["pytest"]:
            return pyproject
    for name, section in _INI_SECTIONS:
        path = repo_dir / name
        if path.is_file() and re.search(rf"^\[{re.escape(section)}\][ \t]*$",
                                        path.read_text(encoding="utf-8", errors="replace"),
                                        re.MULTILINE):
            return path
    return None


def pytest_isolation_args(repo_dir: Path, work_dir: Path) -> list[str]:
    """pytest options that keep every config above the checkout out of the run.

    --rootdir makes node ids relative to repo_dir. --config-file names the
    repo's own config (repo_pytest_config) or, without one, an empty ini
    written to work_dir, so pytest never searches the parent folders.
    --confcutdir stops conftest.py files above repo_dir from loading.
    """
    repo_dir = Path(repo_dir).resolve()
    config = repo_pytest_config(repo_dir)
    if config is None:
        work_dir = Path(work_dir).resolve()
        work_dir.mkdir(parents=True, exist_ok=True)
        config = work_dir / EMPTY_CONFIG
        config.write_text("[pytest]\n", encoding="utf-8")
    return [f"--rootdir={repo_dir}", f"{CONFIG_FILE_OPTION}={config}", f"--confcutdir={repo_dir}"]


def pytest_version(text: str) -> str:
    """'9.2.0' from `pytest --version` output (old or new form), else 'version unknown'."""
    found = re.search(r"pytest(?: version)? (\d[^\s,]*)", text)
    return found.group(1) if found else "version unknown"


def require_config_file_option(python: Path, out_dir: Path, env: dict[str, str]) -> None:
    """Raise ScanError if the target's pytest has no --config-file option.

    Runs `pytest --help` (and `--version` to name it in the error). If pytest
    cannot even show its help, this returns: the test run itself then fails
    with no JUnit XML, because the isolation options are always passed.
    """
    log = out_dir / "pytest-help.log"
    try:
        done = run_process([str(python), "-m", "pytest", "--help"], cwd=out_dir, env=env,
                           timeout_s=GIT_TIMEOUT_S, log=log, extra_rules=RULES)
    except CommandDenied as denied:
        raise ScanError(f"pytest --help: {denied}") from denied
    text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else done.output_tail
    if done.timed_out or done.exit_status != 0 or CONFIG_FILE_OPTION in text:
        return
    version_log = out_dir / "pytest-version.log"
    version = run_process([str(python), "-m", "pytest", "--version"], cwd=out_dir, env=env,
                          timeout_s=GIT_TIMEOUT_S, log=version_log, extra_rules=RULES)
    version_text = (version_log.read_text(encoding="utf-8", errors="replace")
                    if version_log.exists() else version.output_tail)
    raise ScanError(
        f"the target's pytest ({pytest_version(version_text)}) has no {CONFIG_FILE_OPTION} "
        "option, so Witness cannot keep a pytest config outside the checkout out of the "
        f"run; install a newer pytest with --install. log: {log}")


# ---- git -------------------------------------------------------------------------


def _resolve(steps: _Steps, repo_dir: Path, ref: str, what: str) -> str:
    if not re.fullmatch(_REF, ref):
        raise ScanError(f"{what} is not a valid ref: {ref!r}")
    env = target_env()

    def rev_parse(candidate: str) -> str | None:
        try:
            _, out = steps.run(f"resolve-{what}", [
                "git", "-c", "core.hooksPath=/dev/null", "rev-parse", "--verify", "--quiet",
                "--end-of-options", f"{candidate}^{{commit}}"], repo_dir, env, GIT_TIMEOUT_S)
        except ScanError:
            return None
        sha = out.strip().splitlines()[-1] if out.strip() else ""
        return sha if re.fullmatch(_SHA, sha) else None

    for candidate in (ref, f"origin/{ref}"):
        if sha := rev_parse(candidate):
            return sha
    if re.fullmatch(_SHA, ref):  # a commit no branch points to: ask for it by id
        try:
            steps.run(f"fetch-{what}", ["git", "-c", "core.hooksPath=/dev/null", "fetch",
                                        "--quiet", "origin", ref], repo_dir, env, GIT_TIMEOUT_S)
        except ScanError:
            pass
        if sha := rev_parse(ref):
            return sha
    raise ScanError(f"{what} {ref!r} was not found in the repository; log: {steps.log}")


def _check_ancestor(steps: _Steps, repo_dir: Path, last_good: str, ref: str) -> None:
    if last_good == ref:
        raise ScanError("last good commit is the same commit as ref; it must be earlier")
    status, _ = steps.run("is-ancestor", [
        "git", "-c", "core.hooksPath=/dev/null", "merge-base", "--is-ancestor", last_good, ref],
        repo_dir, target_env(), GIT_TIMEOUT_S, ok=(0, 1))
    if status != 0:
        raise ScanError(f"last good commit {last_good} is not an ancestor of {ref}")


# ---- install -----------------------------------------------------------------------


def _pip(python: Path, *args: str) -> list[str]:
    return [str(python), "-m", "pip", "install", *args]


def _default_install(steps: _Steps, repo_dir: Path, python: Path, env: dict[str, str]) -> None:
    """`-e .[test]`; if that fails or there is no test extra, requirements*.txt too."""
    is_project = any((repo_dir / name).is_file() for name in PROJECT_FILES)
    requirements = sorted(p.name for p in repo_dir.glob("requirements*.txt")
                          if p.is_file() and re.fullmatch(_REQUIREMENTS, p.name))
    installed = False
    if is_project:
        try:
            _, out = steps.run("install-test-extra", _pip(python, "-e", ".[test]"),
                               repo_dir, env, INSTALL_TIMEOUT_S)
            if NO_TEST_EXTRA not in out:
                return
            installed = True  # the project went in; only its test extra is missing
        except ScanError:
            pass
        if not installed:
            steps.run("install-project", _pip(python, "-e", "."), repo_dir, env,
                      INSTALL_TIMEOUT_S)
    for name in requirements:
        steps.run("install-requirements", _pip(python, "-r", name), repo_dir, env,
                  INSTALL_TIMEOUT_S)


def _user_install(steps: _Steps, repo_dir: Path, venv: Path, env: dict[str, str],
                  install_cmd: Sequence[str]) -> None:
    argv = list(install_cmd)
    if not argv or not all(isinstance(a, str) and a for a in argv):
        raise ScanError("install command is empty")
    # `pip` or `python` means the target's own, never Witness's.
    own = venv_python(venv).parent / Path(argv[0]).name
    for candidate in (own, own.with_suffix(".exe")):
        if Path(argv[0]).name == argv[0] and candidate.is_file():
            argv[0] = str(candidate)
            break
    exact = AllowRule(name="scan-user-install", argv=[re.escape(a) for a in argv])
    steps.run("install-command", argv, repo_dir, env, INSTALL_TIMEOUT_S,
              rules=(*RULES, exact))


# ---- the two entry points ------------------------------------------------------------


def prepare_target(
    repo: str,
    ref: str,
    out_dir: Path,
    *,
    install_cmd: Sequence[str] | None = None,
    last_good: str | None = None,
) -> Target:
    """Check out `repo` at `ref` under `out_dir` and install it in a fresh environment.

    repo: `owner/name`, an https git URL, or a local folder.
    ref: branch, tag or sha; resolved to a full sha (Target.ref_sha). A sha no
        branch points to is fetched by id.
    out_dir: directory owned by this scan. Writes repo/, venv/, logs/ and
        install.log under it.
    install_cmd: argv list run in the checkout, without a shell. A bare `pip`
        or `python` means the target's environment. None means the default:
        `pip install -e .[test]`; if that fails or the project has no `test`
        extra, also `pip install -e .` (when needed) and every
        requirements*.txt at the repo root. A repo with no project file gets
        only its requirements. Then always pytest, pytest-randomly and
        pytest-xdist.
    last_good: optional ref of a known good commit; resolved to a full sha
        (Target.last_good_sha). It must be an ancestor of ref and not ref itself.

    Raises ScanError naming the failed step, with the last lines of the log.
    Does not run any tests.
    """
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    repo_dir, venv, install_log = out_dir / "repo", out_dir / "venv", out_dir / "install.log"
    if repo_dir.exists() or venv.exists():
        raise ScanError(f"{out_dir} already holds a scan; give a new folder")
    source = clone_source(repo)
    steps = _Steps(out_dir, install_log)
    install_log.write_text(f"witness scan: {repo} at {ref}\n\n", encoding="utf-8")

    steps.run("clone", ["git", "-c", "core.hooksPath=/dev/null", "clone", "--quiet",
                        "--no-checkout", "--", source, str(repo_dir)],
              out_dir, target_env(), GIT_TIMEOUT_S)
    ref_sha = _resolve(steps, repo_dir, ref, "ref")
    last_good_sha = None
    if last_good is not None:
        last_good_sha = _resolve(steps, repo_dir, last_good, "last-good")
        _check_ancestor(steps, repo_dir, last_good_sha, ref_sha)
    steps.run("checkout", ["git", "-c", "core.hooksPath=/dev/null", "checkout", "--quiet",
                           "--detach", ref_sha], repo_dir, target_env(), GIT_TIMEOUT_S)

    steps.run("venv", venv_command(venv), out_dir, target_env(), INSTALL_TIMEOUT_S)
    python, env = venv_python(venv), target_env(venv)
    if install_cmd is None:
        _default_install(steps, repo_dir, python, env)
    else:
        _user_install(steps, repo_dir, venv, env, install_cmd)
    steps.run("install-test-tools", _pip(python, *TEST_TOOLS), repo_dir, env,
              INSTALL_TIMEOUT_S)
    return Target(repo=repo, ref_sha=ref_sha, last_good_sha=last_good_sha,
                  repo_dir=repo_dir, python=python, install_log=install_log)


def run_tests(
    target: Target,
    out_dir: Path,
    *,
    tests: Sequence[str] | None = None,
) -> Path:
    """Run the target's test suite once and return the path of its JUnit XML.

    Runs `pytest -p no:randomly -p no:cacheprovider --junitxml=<out_dir>/junit.xml`
    plus pytest_isolation_args in the checkout, with the explicit test ids if
    given. First checks that the target's pytest has --config-file. Output goes to
    <out_dir>/pytest.log. Failing tests are a normal outcome and do not raise.
    Raises ScanError only when no JUnit XML was produced (pytest crashed, could
    not start or timed out), when a test id is not a test id, or when the
    target's pytest has no --config-file option.
    """
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    junit, log = out_dir / "junit.xml", out_dir / "pytest.log"
    junit.unlink(missing_ok=True)  # never return a stale report
    ids = list(tests or [])
    for test_id in ids:
        if not re.fullmatch(_TEST_ID, test_id):
            raise ScanError(f"not a test id: {test_id!r}")
    venv = target.python.parent.parent
    require_config_file_option(target.python, out_dir, target_env(venv))
    argv = [str(target.python), "-m", "pytest", "-p", "no:randomly", "-p", "no:cacheprovider",
            f"--junitxml={junit}", *pytest_isolation_args(target.repo_dir, out_dir), *ids]
    try:
        done = run_process(argv, cwd=target.repo_dir, env=target_env(venv),
                           timeout_s=TEST_TIMEOUT_S, log=log, extra_rules=RULES)
    except CommandDenied as denied:
        raise ScanError(f"pytest: {denied}") from denied
    if not junit.is_file():
        status = "timed out" if done.timed_out else f"exit {done.exit_status}"
        raise ScanError(f"pytest produced no JUnit XML ({status}); log: {log}\n"
                        f"{_tail(done.output_tail)}")
    return junit
