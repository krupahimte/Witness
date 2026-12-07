"""Person B: map JUnit testcase identities to exact pytest node ids for `witness scan`.

pytest's JUnit XML (junit_family xunit2, the default) has no node id, only
`classname` and `name`, so extraction blocks every scan failure unless it is
given a reviewed IdentityMapping. This module builds those mappings:

1. Preferred: the target's own pytest collection (`--collect-only -q`, same
   environment, same commit, same working tree and the same pinned rootdir
   and config (target.pytest_isolation_args) as the test run). A JUnit
   identity maps only when exactly one collected node id converts to the
   same (classname, name), the way pytest's junitxml plugin converts it,
   and whose file exists under the checkout (a prefixed id such as
   `scan-out/repo/tests/...` is listed as a candidate, never mapped).
2. Only if collection gives no node ids at all: the split of `classname`
   whose `.py` file exists in the checkout. The evidence says so.

Zero or several candidates is never guessed: the test gets a problem that
lists the candidates. Every decision is returned so it can be saved and
reviewed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from witness.extraction import IdentityMapping
from witness.guard.allowlist import CommandDenied
from witness.harness.process import run_process
from witness.ingestion.models import TestExecutionRecord
from witness.rules import AllowRule
from witness.scan.models import Target
from witness.scan.target import RULES, pytest_isolation_args, target_env

COLLECT_TIMEOUT_S = 600
_PY = r"(.*[/\\])?python(3(\.\d+)*)?(\.exe)?"
_TEST_ID = r"[^-\s][^\x00\r\n]*\.py(::[^\x00\r\n]+)?"
COLLECT_RULE = AllowRule(
    name="scan-collect",
    argv=[_PY, "-m", "pytest", "--collect-only", "-q", "-p", "no:randomly",
          "-p", "no:cacheprovider", r"--rootdir=.+", r"--config-file=.+", r"--confcutdir=.+"],
    rest=_TEST_ID,
)
# A node id line of `pytest --collect-only -q`: a .py path, then ::.
_NODE_LINE = re.compile(r"^[^\s:][^\r\n]*?\.py::\S")


@dataclass
class Collection:
    """Node ids pytest collected, or None when collection gave none."""

    node_ids: list[str] | None
    exit_status: int | None
    note: str


@dataclass
class IdentityReport:
    """Mappings for extract(), and one reviewable row per JUnit identity."""

    mappings: dict[str, IdentityMapping] = field(default_factory=dict)
    rows: list[dict] = field(default_factory=list)
    problems: dict[str, str] = field(default_factory=dict)


def junit_name(node_id: str) -> tuple[str, str]:
    """(classname, name) as pytest's junitxml plugin writes them for node_id.

    Same steps as pytest's mangle_test_address: split off the parameter part,
    split on '::', turn the path into a dotted module name.
    """
    path, bracket, params = node_id.partition("[")
    names = path.split("::")
    names[0] = re.sub(r"\.py$", "", names[0].replace("/", "."))
    names[-1] += bracket + params
    return ".".join(names[:-1]), names[-1]


def parse_collect_output(text: str) -> list[str]:
    """Node ids from `pytest --collect-only -q` output, in order, without repeats."""
    ids = [line.rstrip() for line in text.splitlines()
           if _NODE_LINE.match(line) and not line.startswith(("ERROR", "FAILED"))]
    return list(dict.fromkeys(ids))


def collect_node_ids(target: Target, out_dir: Path,
                     tests: Sequence[str] | None = None) -> Collection:
    """Run the target's pytest once with --collect-only -q; log to collect.log.

    Node ids are relative to target.repo_dir: rootdir and config are pinned
    as in run_tests, so no pytest config above the checkout is used.
    """
    out_dir = Path(out_dir)
    log = out_dir / "collect.log"
    argv = [str(target.python), "-m", "pytest", "--collect-only", "-q",
            "-p", "no:randomly", "-p", "no:cacheprovider",
            *pytest_isolation_args(target.repo_dir, out_dir), *(tests or [])]
    venv = target.python.parent.parent
    try:
        done = run_process(argv, cwd=target.repo_dir, env=target_env(venv),
                           timeout_s=COLLECT_TIMEOUT_S, log=log,
                           extra_rules=(*RULES, COLLECT_RULE))
    except CommandDenied as denied:
        return Collection(None, None, f"collection refused by the allowlist: {denied}")
    text = (log.read_text(encoding="utf-8", errors="replace")
            if log.exists() else done.output_tail)
    ids = parse_collect_output(text)
    status = "timed out" if done.timed_out else f"exit {done.exit_status}"
    if not ids:
        return Collection(None, done.exit_status, f"pytest --collect-only gave no node ids ({status})")
    return Collection(ids, done.exit_status, f"pytest --collect-only: {len(ids)} node id(s) ({status})")


def _file_candidates(classname: str, name: str, repo_dir: Path) -> list[str]:
    parts = classname.split(".")
    found = []
    for cut in range(1, len(parts) + 1):
        file = "/".join(parts[:cut]) + ".py"
        if (repo_dir / file).is_file():
            found.append("::".join([file, *parts[cut:], name]))
    return found


def _in_checkout(node_id: str, repo_dir: Path) -> bool:
    file = (repo_dir / node_id.partition("::")[0]).resolve()
    return file.is_relative_to(repo_dir.resolve()) and file.is_file()


def map_identities(records: Sequence[TestExecutionRecord], collection: Collection,
                   repo_dir: Path, sha: str) -> IdentityReport:
    """One decision per distinct JUnit identity among records."""
    report = IdentityReport()
    by_name: dict[tuple[str, str], list[str]] = {}
    for node_id in collection.node_ids or []:
        by_name.setdefault(junit_name(node_id), []).append(node_id)
    for record in records:
        identity = record.test_id
        if record.identity_kind != "junit" or identity in report.problems or identity in report.mappings:
            continue
        _file, classname, name = json.loads(identity)
        classname = classname or ""
        outside: list[str] = []
        if collection.node_ids is not None:
            collected = by_name.get((classname, name), [])
            candidates = [c for c in collected if _in_checkout(c, repo_dir)]
            outside = [c for c in collected if c not in candidates]
            source = "collect"
            evidence = f"matched pytest --collect-only at {sha}"
        else:
            candidates = _file_candidates(classname, name, repo_dir)
            source = "file_exists"
            evidence = (f"pytest collection failed ({collection.note}); only candidate "
                        f"whose file exists in the checkout at {sha}")
        row = {"junit_classname": classname, "junit_name": name, "source": source,
               "candidates": candidates, "not_in_checkout": outside, "node_id": None, "evidence": None, "problem": None}
        if len(candidates) == 1:
            report.mappings[identity] = IdentityMapping(
                identity=identity, node_id=candidates[0], evidence=evidence)
            row |= {"node_id": candidates[0], "evidence": evidence}
        else:
            what = "no" if not candidates else f"{len(candidates)}"
            problem = (f"JUnit testcase {classname}::{name}: {what} matching pytest node id(s)"
                       + (f": {', '.join(candidates)}" if candidates else "")
                       + (f"; collected, but the file is not in the checkout {repo_dir}: "
                          f"{', '.join(outside)}" if outside else "")
                       + f" (source: {source})")
            report.problems[identity] = problem
            row["problem"] = problem
        report.rows.append(row)
    return report
