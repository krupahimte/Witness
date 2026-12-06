"""Capture the documented Freezegun cleanup contrast in separate processes.

Raw stdout and JUnit reports are PRIVATE. The capture never assigns a verified
label and never overwrites an existing attempt. Run against a disposable clone,
not a developer's working project. See eval/README.md for pinned setup commands.
"""

import argparse
import json
import os
import platform
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

NODE = "tests/test_class_import.py::test_import_after_start"
DETECTION_SHA = "b46da782a7a051081fd51577749cfc0074db0cc6"


def repeat_selection(node: str, count: int) -> list[str]:
    """Select a repeated parameter without mistaking its neighbour for it."""
    # pytest-repeat changes parameter IDs before pytest performs node selection.
    # Select the function plus a parameter keyword; XML still has to match the
    # exact original parameter identity and expected target execution count.
    if count > 1 and "[" in node:
        function, parameter = node[:-1].split("[", 1)
        if not re.fullmatch(r"[A-Za-z0-9_]+", parameter):
            raise ValueError("repeat selection supports one simple parameter keyword only")
        return [function, "-k", parameter]
    return [node]


def target_outcomes(xml: Path, node: str = NODE) -> list[dict]:
    """Keep duplicate executions, and judge each target rather than the job."""
    root = ET.fromstring(xml.read_bytes())
    outcomes = []
    filename, name = node.split("::", 1)
    classname = filename.removesuffix(".py").replace("/", ".")
    if "::" in name:
        raise ValueError("this pilot adapter supports module-level targets only")
    repeated = (re.escape(name[:-1])+r"-[12]-2\]" if "[" in name
                else re.escape(name)+r"\[[12]-2\]")
    pattern = "(?:"+re.escape(name)+"|"+repeated+")"
    for test in root.iter("testcase"):
        if not re.fullmatch(pattern, test.get("name", "")):
            continue
        if test.get("classname") != classname:
            continue
        failure, error, skipped = test.find("failure"), test.find("error"), test.find("skipped")
        outcome = ("failed" if failure is not None else "error" if error is not None
                   else "skipped" if skipped is not None else "passed")
        detail = failure if failure is not None else error
        text = (detail.text or "") if detail is not None else ""
        # This is a factual symptom check, NOT a diagnosis or an answer label.
        # The assertion may also occur in a harmless source-context line when
        # a LATER assertion failed. Only pytest's pointed '>' line is evidence.
        documented_assertion = re.compile(
            r"(?m)^>\s+assert ['\"]tests\.another_module['\"] not in sys\.modules\.keys\(\)")
        outcomes.append({"ordinal": len(outcomes)+1, "reported_name": test.get("name"),
                         "outcome": outcome,
                         "documented_assertion_seen": bool(documented_assertion.search(text))})
    return outcomes


def capture(repo: Path, python: Path, output: Path, attempts: int = 3,
            node: str = NODE, candidate_id: str = "C001") -> dict:
    repo, python, output = repo.resolve(), python.absolute(), output.resolve()
    checkout = Path(__file__).resolve().parents[1]
    if output.is_relative_to(checkout) or output.is_relative_to(repo):
        raise ValueError("private capture must live outside Witness and candidate checkouts")
    if not 1 <= attempts <= 15:
        raise ValueError("attempts must be between 1 and 15")
    if not re.fullmatch(r"tests/[\w/]+\.py::test_\w+(?:\[[\w-]+\])?", node):
        raise ValueError("pilot accepts one module-level test node inside tests/")
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=repo, text=True, timeout=30).strip()
    sha = git("rev-parse", "HEAD")
    if sha != DETECTION_SHA:
        raise ValueError(f"expected catalogue detection SHA {DETECTION_SHA}, found {sha}")
    if git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("candidate has modified tracked files")
    output.mkdir(parents=True, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if k.upper() != "SIE_API_KEY"}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    prefix = [str(python), "-m", "pytest", "-vv", "-o", "addopts=",
              "-p", "no:randomly", "-p", "no:cacheprovider",
              "-p", "pytest_repeat", "--repeat-scope=session"]
    executions = []
    for attempt in range(1, attempts+1):
        for scenario, count in (("control", 1), ("trigger", 2)):
            stem = f"{scenario}-{attempt:02d}"
            report = output / f"{stem}.xml"
            command = [*prefix, f"--count={count}", *repeat_selection(node, count), f"--junitxml={report}"]
            start = datetime.now(UTC).isoformat()
            clock = time.perf_counter()
            try:
                run = subprocess.run(command, cwd=repo, env=env, capture_output=True,
                                     timeout=60, check=False)
            except subprocess.TimeoutExpired as error:
                (output / f"{stem}.log").write_bytes((error.stdout or b"")+(error.stderr or b""))
                executions.append({"attempt": attempt, "scenario": scenario,
                                   "started_at": start, "exit_status": None,
                                   "duration_s": time.perf_counter()-clock,
                                   "target_executions": [], "blocker": "timeout"})
                continue
            (output / f"{stem}.log").write_bytes(run.stdout + run.stderr)
            outcomes = target_outcomes(report, node) if report.exists() else []
            executions.append({"attempt": attempt, "scenario": scenario,
                               "started_at": start, "exit_status": run.returncode,
                               "duration_s": time.perf_counter()-clock,
                               "target": node, "repeat_count": count,
                               "selection": repeat_selection(node, count),
                               "target_executions": outcomes,
                               "blocker": None if len(outcomes) == count else "target count mismatch"})
    version = subprocess.check_output([str(python), "--version"], text=True).strip()
    # uv-created environments need not contain pip. Query the candidate's own
    # installed-distribution metadata without modifying its dependencies.
    packages = subprocess.check_output([str(python), "-c",
        "from importlib.metadata import distributions; "
        "print('\\n'.join(sorted(d.metadata['Name']+'=='+d.version for d in distributions())))"],
        text=True).splitlines()
    metadata = {
        "candidate": candidate_id, "repo": "spulec/freezegun", "commit": sha, "test_id": node,
        "source_url": "https://github.com/spulec/freezegun/pull/407" if node == NODE
                      else "https://github.com/TestingResearchIllinois/idoft/blob/master/py-data.csv",
        "python": version, "os": platform.system(), "os_release": platform.release(),
        "dependencies": packages, "workers": 1, "seed": None,
        "timezone": "host default, unchanged and not independently measured",
        "plugin_autoload": False, "origin": "natural",
        "status": "captured_pending_independent_review",
        "command_template": ["python", *prefix[1:], "--count=<1 or 2>", node,
                             "--junitxml=<private-report>"],
        "executions": executions,
        "limitations": ["Repeated same-process execution; not random isolated reruns.",
                        "Only the catalogue detection revision was executed; upstream fix not yet replayed.",
                        "No independent reviewer; excluded from verified benchmark denominators."]}
    (output / "capture.json").write_text(json.dumps(metadata, indent=2)+"\n", encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--node", default=NODE)
    parser.add_argument("--candidate-id", default="C001")
    args = parser.parse_args()
    result = capture(args.repo, args.python, args.output, args.attempts, args.node, args.candidate_id)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
