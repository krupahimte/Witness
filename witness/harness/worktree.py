"""A throwaway copy of a repo, pinned to one exact commit."""

import os
import shutil
import subprocess
import tempfile
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter

from witness.guard.allowlist import require_allowed
from witness.schemas import Commit

GIT_TIMEOUT_S = 120


class WorktreeError(RuntimeError):
    """The requested commit could not be checked out, so no test was run."""


@dataclass(frozen=True)
class Worktree:
    path: Path
    commit: str  # full id, confirmed from the worktree itself


def _git(repo_dir: Path, *args: str) -> str:
    # Inherited GIT_* values could point git at a different repository.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_NO_LAZY_FETCH"] = "1"  # never download missing objects
    argv = ["git", "-c", "core.hooksPath=/dev/null", *args]
    require_allowed(argv)  # decision D41: raises before git starts
    try:
        done = subprocess.run(
            argv,
            cwd=repo_dir, env=env, stdin=subprocess.DEVNULL, capture_output=True,
            encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT_S, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise WorktreeError(f"git {args[0]} did not run: {error}") from error
    if done.returncode != 0:
        raise WorktreeError(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def resolve_commit(repo_dir: Path, commit: str) -> str:
    """Return the full id of a commit that is already on this computer."""
    TypeAdapter(Commit).validate_python(commit)
    full = _git(
        repo_dir, "rev-parse", "--verify", "--end-of-options", f"{commit}^{{commit}}"
    )
    # A branch may have a hex-looking name; git would prefer the branch.
    if not full.startswith(commit):
        raise WorktreeError(f"{commit} is a name in this repo, not a commit id")
    return full


def _remove(repo_dir: Path, path: Path) -> None:
    for _ in range(2):
        try:
            # --force twice also covers a locked worktree.
            _git(repo_dir, "worktree", "remove", "--force", "--force", str(path))
            return
        except WorktreeError as error:
            problem = error
            shutil.rmtree(path, ignore_errors=True)
    # Warn instead of raising, so a cleanup problem cannot discard a RunResult.
    warnings.warn(f"worktree left behind at {path}: {problem}", stacklevel=2)


@contextmanager
def open_worktree(repo_dir: Path, commit: str) -> Iterator[Worktree]:
    """Create a worktree for one run and always delete it afterwards."""
    full = resolve_commit(repo_dir, commit)
    top = Path(_git(repo_dir, "rev-parse", "--show-toplevel"))
    if not top.samefile(repo_dir):
        raise WorktreeError(f"repo_dir must be the top of the repo: {top}")

    parent = Path(tempfile.mkdtemp(prefix="witness-tree-")).resolve()
    path = parent / "tree"
    try:
        try:
            _git(repo_dir, "worktree", "add", "--quiet", "--detach", str(path), full)
            if _git(path, "rev-parse", "HEAD") != full:
                raise WorktreeError("worktree is not at the requested commit")
            yield Worktree(path, full)
        finally:
            if path.exists():
                _remove(repo_dir, path)
    finally:
        shutil.rmtree(parent, ignore_errors=True)
