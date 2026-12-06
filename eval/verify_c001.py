"""Independent cleanup counterfactual for the public C001 demonstration.

Replay the source-documented repeat trigger before and after the one-line test
cleanup from upstream PR 407. This verifies this failure mechanism, not a
production accuracy benchmark. No Witness prediction or model is consulted.
"""

import argparse
import json
import os
import subprocess
from pathlib import Path

from eval.pilot import DETECTION_SHA, NODE, target_outcomes


def verify(repo: Path, python: Path, private: Path) -> dict:
    repo, python, private = repo.resolve(), python.absolute(), private.resolve()
    if private.is_relative_to(Path(__file__).resolve().parents[1]) or private.is_relative_to(repo):
        raise ValueError("private evidence must remain outside both checkouts")
    private.mkdir(parents=True, exist_ok=False)
    tree = private/"candidate"
    subprocess.run(["git", "worktree", "add", "--detach", str(tree), DETECTION_SHA], cwd=repo, check=True)
    env = dict(os.environ)
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    rows = []
    target = tree/"tests/test_class_import.py"
    original = target.read_text(encoding="utf-8")
    before, marker, after = original.rpartition("    assert another_module.get_fake_strftime() is fake_strftime")
    if not marker:
        raise ValueError("pinned cleanup patch location changed")
    fixed = before+marker+"\n    del sys.modules['tests.another_module']"+after
    for stage in ("original", "cleanup"):
        if stage == "cleanup":
            target.write_text(fixed, encoding="utf-8")
        for attempt in range(1, 4):
            xml = private/f"{stage}-{attempt}.xml"
            result = subprocess.run([str(python), "-m", "pytest", "-q", "-o", "addopts=",
                "-p", "no:randomly", "-p", "no:cacheprovider", "-p", "pytest_repeat",
                "--repeat-scope=session", "--count=2", NODE, f"--junitxml={xml}"],
                cwd=tree, env=env, capture_output=True, timeout=60)
            (private/f"{stage}-{attempt}.log").write_bytes(result.stdout+result.stderr)
            rows.append({"stage": stage, "attempt": attempt, "exit_status": result.returncode,
                         "executions": target_outcomes(xml) if xml.exists() else []})
    passed = all([r["outcome"] for r in row["executions"]] ==
                 (["passed", "failed"] if row["stage"] == "original" else ["passed", "passed"])
                 for row in rows)
    passed = passed and all(any(r["documented_assertion_seen"] for r in row["executions"])
                            for row in rows if row["stage"] == "original")
    patch = subprocess.check_output(["git", "diff", "--", "tests/test_class_import.py"], cwd=tree, text=True)
    (private/"cleanup.patch").write_text(patch, encoding="utf-8")
    report = {"cause_check_passed": passed, "repo": "spulec/freezegun", "commit": DETECTION_SHA,
              "test_id": NODE, "source": "https://github.com/spulec/freezegun/pull/407",
              "reviewer": "matched-cleanup-verifier-v1 (automated; peer review still requested)",
              "scope": "public development example, not blind held-out data", "contrasts": rows}
    (private/"proof.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    print(json.dumps({"cause_check_passed": passed,
                      "observed": [{"stage": r["stage"], "outcomes": [t["outcome"] for t in r["executions"]]}
                                   for r in rows]}))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    args = parser.parse_args()
    verify(args.repo, args.python, args.private)
