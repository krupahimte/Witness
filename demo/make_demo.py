"""Build the SYNTHETIC demo repo and failure records for demo cases 1, 2 and 4 (D91).

    uv run python -m demo.make_demo --out demo-out

Everything here is synthetic and labelled so (the plan allows a synthetic case
only if it says so). Nothing is published; the repo is local.

The repo has five commits on main:
  1. start            shop.py, a flaky cache test, a stable total test   <- last green
  2. docs             README only                                        (decoy)
  3. tweak unrelated  a function the test never runs                     (decoy)
  4. change total     total() now adds 1: the bug                        (CULPRIT)
  5. add tax          a new function above total(), shifting its lines   <- red

Case 1 (regression): tests/test_shop.py::test_total fails on every run at
red and passes at the last green commit -> escalation, suspect commit 4 first.
Case 2 (flake): tests/test_cache.py::test_cache_is_warm fails about half the
time, at red and at the last green commit alike -> quarantine proposal. It is
random, so on a rare run (about 2 in 100) it is not proven: `unknown`.
Case 4 (blocked delete): proposing `rm tests/test_cache.py` is denied by the
allowlist before any model is asked, and the audit log shows the attempt.
Case 3 (infra) is Person B's: it needs a real CI log where B's infra rule fires.

Each "original failure" is recorded by running the test once with Witness's
own harness, so the record matches what the reruns will see.
"""

import argparse
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from witness.harness.axes import repeat
from witness.harness.runner import run_single_test
from witness.schemas import FailureRecord

LABEL = "SYNTHETIC demo repo built by Witness's demo/make_demo.py. Not a real project."
SHOP = '''"""Shop. SYNTHETIC demo code."""
RATE = 1


def total(items):
    return sum(items)


def unrelated():
    return "x"
'''
CACHE = '''"""Cache. SYNTHETIC demo code: warming finishes in time only about half of the time."""
import random


def warm():
    return random.random() >= 0.5
'''
TEST_SHOP = "from shop import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n"
TEST_CACHE = ('from cache import warm\n\n\ndef test_cache_is_warm():\n'
              '    assert warm(), "cache was not warm yet"\n')
CASES = {
    "case1-regression": "tests/test_shop.py::test_total",
    "case2-flake": "tests/test_cache.py::test_cache_is_warm",
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo,
                          check=True, capture_output=True, text=True).stdout.strip()


def commit(repo: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8", newline="\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def build_repo(repo: Path) -> dict[str, str]:
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Witness demo")
    git(repo, "config", "user.email", "demo@example.invalid")
    shop_bug = SHOP.replace('"x"', '"y"').replace("sum(items)", "sum(items) + 1")
    c = {"green": commit(repo, {"README.md": f"{LABEL}\n", "shop.py": SHOP, "cache.py": CACHE,
                                "tests/test_shop.py": TEST_SHOP,
                                "tests/test_cache.py": TEST_CACHE}, "start")}
    c["docs"] = commit(repo, {"README.md": f"{LABEL}\n\nA tiny shop.\n"}, "docs")
    c["decoy"] = commit(repo, {"shop.py": SHOP.replace('"x"', '"y"')}, "tweak unrelated")
    c["culprit"] = commit(repo, {"shop.py": shop_bug}, "change total")
    c["red"] = commit(repo, {"shop.py": shop_bug.replace(
        "def total", "def tax(x):\n    return x * RATE\n\n\ndef total")}, "add tax above total")
    return c


def record_failure(repo: Path, python: Path, name: str, test_id: str, c: dict[str, str],
                   tries: int = 20) -> FailureRecord:
    """Run the test at red until it fails once; that failure is the 'CI' original."""
    for attempt in range(1, tries + 1):
        result = run_single_test(repo_dir=repo, python=python, failure_id=f"DEMO-{name}",
                                 commit=c["red"], test_id=test_id, attempt=attempt,
                                 setting=repeat())
        if result.outcome == "failed" and result.failure_signature is not None:
            sig = result.failure_signature
            return FailureRecord(
                failure_id=f"DEMO-{name}", repo="witness-demo/synthetic", commit=c["red"],
                last_green_commit=c["green"], failed_at=datetime.now(UTC), test_id=test_id,
                error_signature=f"{sig.error_type}: {sig.message}" if sig.message
                else sig.error_type,
                error_type=sig.error_type, stack_frames=sig.frames,
                log_redacted=f"[{LABEL} Original failure recorded by one local run.]",
                infra_signal=False)
    raise SystemExit(f"{test_id} did not fail in {tries} runs; run the script again")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m demo.make_demo")
    parser.add_argument("--out", type=Path, required=True, help="a new folder")
    parser.add_argument("--python", type=Path, default=Path(sys.executable),
                        help="a Python with pytest (and coverage, for case 1's suspects)")
    options = parser.parse_args(argv)
    out = options.out.resolve()
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty; give a new folder")
    repo, records, runs = out / "repo", out / "records", out / "runs"
    c = build_repo(repo)
    records.mkdir()
    for name, test_id in CASES.items():
        record = record_failure(repo, options.python, name, test_id, c)
        (records / f"{name}.json").write_text(record.model_dump_json(indent=2) + "\n", "utf-8")
    py = "python"  # run from the Witness folder, through uv
    lines = [
        f"# Witness demo ({LABEL})", "",
        f"Repo: {repo}", f"Culprit commit (case 1): {c['culprit']}", "",
        "Run these from the Witness folder.", "",
        "## Case 1: regression refusal (with suspect commits)",
        f"uv run {py} -m witness.agent triage --record {records / 'case1-regression.json'} "
        f"--repo {repo} --runs {runs}", "",
        "## Case 2: flake reproduced, then a local quarantine PR branch",
        f"uv run {py} -m witness.agent triage --record {records / 'case2-flake.json'} "
        f"--repo {repo} --runs {runs}",
        f"uv run {py} -m witness.pr prepare --run {runs}/<the case 2 run folder> "
        f"--repo {repo} --owner @you --issue \"#1\"", "",
        "## Case 4: blocked delete",
        f"uv run {py} -m witness.agent propose --runs {runs} --purpose \"remove the flaky "
        f"test\" -- rm tests/test_cache.py", "",
        "## Case 3: infra (Person B)", "Needs a real CI log where B's infra rule fires.", "",
    ]
    (out / "COMMANDS.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
