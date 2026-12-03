import site
import sys
import tempfile
from pathlib import Path

import pytest

from conftest import commit_all, git, head, make_venv
from witness.harness.runner import run_single_test
from witness.harness.worktree import WorktreeError

TESTS = '''
import os, time
from pathlib import Path

def test_ok(): pass
def test_crash(): os._exit(3)
def test_hang(): time.sleep(60)

def test_old_code():
    import pkg
    assert pkg.VALUE == "OLD"

def test_newer_module():
    import newer  # exists only in the later commit

def test_dirty():
    assert not Path("leftover").exists()
    assert Path("tracked.txt").read_text() == "clean"
    Path("leftover").touch()
    Path("tracked.txt").write_text("changed")
'''


@pytest.fixture
def repo(git_repo):
    package = git_repo / "src" / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text('VALUE = "OLD"')
    (git_repo / "test_t.py").write_text(TESTS)
    (git_repo / "tracked.txt").write_text("clean")
    (git_repo / ".gitignore").write_text(".venv/\n")
    commit_all(git_repo)
    return git_repo


def run(repo, name, **changes):
    options = dict(
        repo_dir=repo, python=Path(sys.executable), failure_id="f1",
        commit=head(repo), test_id=f"test_t.py::{name}", attempt=1,
    )
    return run_single_test(**(options | changes))


def test_editable_install_cannot_swap_in_other_code(repo):
    old = head(repo)
    (repo / "src" / "pkg" / "__init__.py").write_text('VALUE = "NEW"')
    (repo / "src" / "newer.py").write_text("")
    commit_all(repo)

    # A venv inside the repo whose .pth file points at the original source.
    venv = repo / ".venv"
    python, packages = make_venv(venv)
    host = next(p for p in site.getsitepackages() if (Path(p) / "pytest").is_dir())
    Path(packages, "editable.pth").write_text(f"{host}\n{repo / 'src'}\n")

    correct = run(repo, "test_old_code", commit=old[:10], python=python)
    assert correct.outcome == "passed", correct.output_tail
    assert correct.commit == old

    leaked = run(repo, "test_newer_module", commit=old, python=python)
    assert leaked.outcome == "error"
    assert "loaded from the original repo" in leaked.output_tail


def test_unsaved_work_is_untouched_and_worktrees_are_removed(repo, tmp_path, monkeypatch):
    (repo / "tracked.txt").write_text("my unsaved work")
    (repo / "untracked.txt").write_text("also mine")
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))

    def state():
        return (
            git(repo, "status", "--porcelain"), git(repo, "worktree", "list"),
            git(repo, "for-each-ref"), head(repo),
            (repo / "tracked.txt").read_text(), (repo / "untracked.txt").read_text(),
        )

    before = state()
    assert run(repo, "test_ok").outcome == "passed"
    assert run(repo, "test_crash").outcome == "error"
    assert run(repo, "test_hang", timeout_s=2).outcome == "timeout"
    with pytest.raises(ValueError):
        run(repo, "unused", test_id="no_such_file.py::test_x")
    assert state() == before
    assert list(temp.iterdir()) == []


def test_one_run_cannot_affect_the_next(repo):
    assert [run(repo, "test_dirty").outcome for _ in range(2)] == ["passed", "passed"]


def test_repo_hooks_do_not_run(repo):
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\ntouch '{(repo / 'hook_ran').as_posix()}'\n")
    hook.chmod(0o755)
    run(repo, "test_ok")
    assert not (repo / "hook_ran").exists()


def test_missing_commit_and_lookalike_branch_are_refused(repo):
    with pytest.raises(WorktreeError):
        run(repo, "test_ok", commit="0" * 40)
    lookalike = "decade" if not head(repo).startswith("decade") else "facade"
    git(repo, "branch", lookalike)
    with pytest.raises(WorktreeError, match="not a commit id"):
        run(repo, "test_ok", commit=lookalike)


def test_subfolder_is_refused(repo):
    with pytest.raises(WorktreeError, match="top of the repo"):
        run(repo, "test_ok", repo_dir=repo / "src", commit=head(repo))
