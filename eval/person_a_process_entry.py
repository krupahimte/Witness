"""Independent bounded child-cleanup probe through A's allowlisted pytest runner."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path


def probe(source: Path, private: Path) -> dict:
    source, private = source.resolve(), private.resolve()
    if private.is_relative_to(source) or private.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("probe artifacts must remain outside both source checkouts")
    private.mkdir(parents=True, exist_ok=False)
    os.environ.pop("SIE_API_KEY", None)
    sys.path.insert(0, str(source))
    from witness.harness.axes import repeat
    from witness.harness.runner import run_single_test
    repo = private/"candidate"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    starts = {name: private/f"{name}-started" for name in ("normal", "timeout")}
    markers = {name: private/f"{name}-child-finished" for name in starts}
    text = "import subprocess,sys,time\nfrom pathlib import Path\n"
    for name in starts:
        # The timeout marker must be scheduled AFTER the parent's deadline.
        # Otherwise a marker written before cleanup says nothing about survival.
        delay = 12 if name == "timeout" else 3
        child = f"import time; from pathlib import Path; time.sleep({delay}); Path({str(markers[name])!r}).write_text('finished')"
        text += (f"\ndef test_{name}():\n"
                 f"    subprocess.Popen([sys.executable,'-c',{child!r}])\n"
                 f"    Path({str(starts[name])!r}).write_text('started')\n")
        if name == "timeout":
            text += "    time.sleep(60)\n"
    (repo/"test_child.py").write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "test_child.py"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=Witness bounded probe", "-c", "user.email=probe@example.invalid",
                    "commit", "-qm", "Bounded child cleanup probe"], cwd=repo, check=True)
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    rows = []
    for name in starts:
        result = run_single_test(repo_dir=repo, python=Path(sys.executable), failure_id="process-"+name,
            commit=sha, test_id=f"test_child.py::test_{name}", attempt=1, setting=repeat(),
            timeout_s=8 if name == "timeout" else 20)
        time.sleep(13 if name == "timeout" else 4)
        started, survived = starts[name].exists(), markers[name].exists()
        passed = started and not survived and result.outcome == ("timeout" if name == "timeout" else "passed")
        rows.append(dict(scenario=name, parent_outcome=result.outcome, child_spawn_confirmed=started,
                         child_survived=survived, check_passed=passed,
                         child_marker_delay_s=12 if name == "timeout" else 3,
                         parent_timeout_s=8 if name == "timeout" else 20))
    report = dict(source_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip(),
                  platform=sys.platform, checks=rows, all_checks_passed=all(r["check_passed"] for r in rows))
    (private/"result.json").write_text(json.dumps(report, indent=2)+"\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(probe(args.source, args.private)))
