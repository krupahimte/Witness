"""Small, explicitly CONSTRUCTED product-regression pilot in real Freezegun.

The cause oracle is a matched intervention, not a Witness verdict: unchanged
tests pass at the parent, a documented product-only patch introduces failures,
and a fresh checkout of the parent clears them. Labels freeze before inference.
This is one correlated development group, not a natural/held-out benchmark.
"""

import argparse
import hashlib
import json
import os
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

BASE = "b46da782a7a051081fd51577749cfc0074db0cc6"
NODE = "tests/test_class_import.py::test_import_after_start"
PRODUCT_LINE = "        datetime.datetime = FakeDatetime"


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=repo, text=True, timeout=60).strip()


def outcome(xml: Path) -> str:
    cases = [c for c in ET.fromstring(xml.read_bytes()).iter("testcase")
             if c.get("classname") == "tests.test_class_import"
             and c.get("name") == "test_import_after_start"]
    if len(cases) != 1:
        return "error"
    case = cases[0]
    if case.find("error") is not None:
        return "error"
    if case.find("skipped") is not None:
        return "skipped"
    return "failed" if case.find("failure") is not None else "passed"


def execute(tree: Path, python: Path, evidence: Path, stem: str) -> dict:
    xml = evidence/f"{stem}.xml"
    command = [str(python), "-m", "pytest", "-q", "-o", "addopts=", "-p", "no:randomly",
               "-p", "no:cacheprovider", NODE, f"--junitxml={xml}"]
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("SIE_API_KEY", "PYTHONPATH")}
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    start, clock = datetime.now(UTC).isoformat(), time.perf_counter()
    run = subprocess.run(command, cwd=tree, env=env, capture_output=True, timeout=60)
    (evidence/f"{stem}.log").write_bytes(run.stdout+run.stderr)
    return {"artifact": xml.name, "started_at": start, "exit_status": run.returncode,
            "duration_s": time.perf_counter()-clock,
            "outcome": outcome(xml) if xml.exists() else "error",
            "artifact_sha256": hashlib.sha256(xml.read_bytes()).hexdigest() if xml.exists() else None}


def verify_manifest(private: Path, manifest: list[dict]) -> None:
    """Recheck raw artifacts and product-only changes before assigning labels."""
    if not manifest or len({c["case_id"] for c in manifest}) != len(manifest):
        raise ValueError("empty or duplicate controlled cases")
    for case in manifest:
        folder = private/case["case_id"]
        tree = folder/"candidate"
        if case["parent_commit"] != BASE or case["test_id"] != NODE:
            raise ValueError("unexpected controlled target")
        changed = git(tree, "diff", "--name-only", BASE, case["commit"]).splitlines()
        if changed != ["freezegun/api.py"]:
            raise ValueError("control changed files beyond the product intervention")
        for stage in ("parent", "changed", "restored"):
            rows = case[stage]
            if len(rows) != (8 if stage == "changed" else 2):
                raise ValueError("incomplete matched-control executions")
            for row in rows:
                artifact = folder/"evidence"/row["artifact"]
                if (hashlib.sha256(artifact.read_bytes()).hexdigest() != row["artifact_sha256"]
                        or outcome(artifact) != row["outcome"]):
                    raise ValueError("raw control evidence changed")
                expected = 1 if row["outcome"] == "failed" else 0
                if row["outcome"] not in ("passed", "failed") or row["exit_status"] != expected:
                    raise ValueError("control contains an execution error")
            if stage != "changed" and any(r["outcome"] != "passed" for r in rows):
                raise ValueError("parent/restored control does not pass")
        if not any(r["outcome"] == "failed" for r in case["changed"]):
            raise ValueError("product intervention did not cause a failure")


def build(repo: Path, python: Path, private: Path) -> list[dict]:
    repo, python, private = repo.resolve(), python.absolute(), private.resolve()
    if private.is_relative_to(Path(__file__).resolve().parents[1]) or private.is_relative_to(repo):
        raise ValueError("controlled evidence/answer store must be outside both shared checkouts")
    private.mkdir(parents=True, exist_ok=False)
    cases = []
    for case_id, expression in (
        ("E101", "real_datetime"),
        ("E102", "(FakeDatetime if __import__('secrets').randbelow(2) else real_datetime)"),
    ):
        folder = private/case_id
        folder.mkdir()
        tree = folder/"candidate"
        git(repo, "worktree", "add", "--detach", str(tree), BASE)
        evidence = folder/"evidence"
        evidence.mkdir()
        before = (tree/"tests/test_class_import.py").read_bytes()
        parent = [execute(tree, python, evidence, f"parent-{i:02d}") for i in range(1, 3)]
        product = tree/"freezegun/api.py"
        source = product.read_text(encoding="utf-8")
        if source.count(PRODUCT_LINE) != 1:
            raise ValueError("pinned product patch location changed")
        product.write_text(source.replace(PRODUCT_LINE, "        datetime.datetime = "+expression),
                           encoding="utf-8")
        git(tree, "add", "freezegun/api.py")
        git(tree, "-c", "user.name=Witness controlled experiment", "-c", "user.email=controlled@example.invalid",
            "commit", "-m", f"CONSTRUCTED {case_id}: break datetime freezing for causal evaluation")
        commit = git(tree, "rev-parse", "HEAD")
        patch = git(tree, "diff", BASE, commit, "--", "freezegun/api.py")
        (folder/"product.patch").write_text(patch+"\n", encoding="utf-8")
        red = [execute(tree, python, evidence, f"changed-{i:02d}") for i in range(1, 9)]
        git(tree, "checkout", "--detach", BASE)
        restored = [execute(tree, python, evidence, f"restored-{i:02d}") for i in range(1, 3)]
        git(tree, "checkout", "--detach", commit)
        unchanged_test = before == (tree/"tests/test_class_import.py").read_bytes()
        failures = [r for r in red if r["outcome"] == "failed"]
        verified = bool(failures and unchanged_test and
                        all(r["outcome"] == "passed" for r in parent+restored) and
                        all(r["outcome"] in ("passed", "failed") for r in red))
        result = {"case_id": case_id, "origin": "constructed", "repo": "spulec/freezegun",
                  "test_id": NODE, "parent_commit": BASE, "commit": commit,
                  "changed_file": "freezegun/api.py", "test_unchanged": unchanged_test,
                  "parent": parent, "changed": red, "restored": restored,
                  "causal_check_passed": verified,
                  "original_failure": failures[0] if failures else None,
                  "reviewer": "matched-control-verifier-v1 (automated; human review still requested)",
                  "group_id": "freezegun-datetime-mapping-development-pilot",
                  "split": "development", "expression": expression,
                  "limitations": ["Fault injection, not a naturally occurring regression.",
                                  "Both cases share one library/test/parent; not independent samples.",
                                  "Intermittent case uses unseeded OS-backed randomness; outcomes may differ on replay."]}
        (folder/"causal-proof.json").write_text(json.dumps(result, indent=2)+"\n", encoding="utf-8")
        cases.append(result)
        print(json.dumps({"case_id": case_id, "causal_check_passed": verified,
                          "changed_outcomes": [r["outcome"] for r in red]}), flush=True)
    (private/"manifest.json").write_text(json.dumps(cases, indent=2)+"\n", encoding="utf-8")
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    args = parser.parse_args()
    build(args.repo, args.python, args.private)
