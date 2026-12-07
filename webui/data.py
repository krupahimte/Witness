"""Read one investigation run folder into what the Investigation Detail page shows.

Read-only. Every value comes from a file the CLI saved (audit.jsonl,
run_results.jsonl, investigation.json, recipe.json, suspects.json,
agent_report.json); anything a file does not say stays None and the page
says so. The verdict is never recomputed: the deciding rule is named from
the saved Verdict's own fields, following the rule order in witness/verdict.py.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

from witness.audit import CLOSING, AuditEntry, verify_audit
from witness.rules import load_rules
from witness.schemas import RunResult
from witness.verdict import SETUP_ERRORS

AXES = ("repeat", "environment", "isolation", "shuffled_order", "xdist")
AXIS_LABEL = {
    "repeat": "Repeat",
    "environment": "Environment",
    "isolation": "Isolation",
    "shuffled_order": "Shuffled order",
    "xdist": "xdist",
}
AXIS_CHANGES = {
    "repeat": "same test and settings, again",
    "environment": "time zone and locale",
    "isolation": "its file only, target last",
    "shuffled_order": "random order within the file",
    "xdist": "parallel workers",
}
DOCUMENTS = ("proposal.md", "escalation.md", "recipe.md")
NOT_REPRODUCED = "the original failure was not reproduced"  # witness/verdict.py wording
RULES_FILE = Path(__file__).resolve().parent.parent / "rules.yaml"


@dataclass
class Run:
    run_id: str
    commit: str
    axis: str
    attempt: int
    outcome: str
    kind: str  # pass | same | diff | unclear | skipped | error | timeout
    duration_s: float
    seed: int | None
    workers: int
    env: dict
    order: list
    exit_status: int | None
    output_tail: str
    error_type: str | None
    location: str | None
    on_failing: bool
    evidence: bool = False


@dataclass
class Condition:
    text: str
    value: str
    met: bool | None  # None: informational


@dataclass
class Rule:
    number: int
    title: str
    summary: str
    conditions: list[Condition] = field(default_factory=list)


@dataclass
class Investigation:
    folder: str
    failure_id: str | None
    test_id: str | None
    repo: str | None
    commit: str | None
    last_green: str | None
    status: str  # running | finished | incomplete
    stop_reason: str | None
    skipped_axes: list[str]
    control_note: str | None
    rules: dict
    order: list[str]
    order_source: str | None
    order_reason: str | None
    decide: str | None
    decide_conf: float | None
    llm: str | None
    runs: list[Run]
    damaged_lines: list[int]
    unfinished_line: bool
    runs_unreadable: str | None
    missing_evidence_runs: list[str]
    verdict: dict | None
    rule: Rule | None
    outcome: str | None
    document: str | None
    expires: str | None
    needs_approval: bool | None
    recipe: dict | None
    suspects: dict | None
    audit: list[AuditEntry]
    audit_problems: list[str]
    audit_closed: bool
    original_type: str | None
    original_location: str | None
    synthetic: bool
    started: str | None
    ended: str | None
    approvals: list[AuditEntry]
    prs: list[AuditEntry]
    explanation_source: str | None = None   # "code" or "llm" (agent_report.json)
    text_checks: list[AuditEntry] = field(default_factory=list)  # guard checks on model text
    actions: list[AuditEntry] = field(default_factory=list)      # command checks (allowlist, guard)
    triage: dict | None = None       # triage.json, as saved (Person B's `witness triage`)
    prediction: dict | None = None   # prediction.json, as saved

    @property
    def replayed(self) -> bool:
        """The runs were replayed from a saved run folder, not rerun now."""
        return ((self.prediction or {}).get("cost") or {}).get("mode") == "replay"

    @property
    def models_ran(self) -> bool:
        """A model call or a model-chosen axis order is on record."""
        if self.triage is not None:
            return bool(self.triage.get("model_calls")) or self.triage.get("axis_order_source") == "model"
        return self.order_source == "llm" or bool(self.decide) or bool(self.llm)

    @property
    def command_check(self) -> bool:
        """A `witness.agent propose` folder: one checked command, no investigation."""
        return bool(self.actions) and all(x.kind == "action" for x in self.audit)

    @property
    def red(self) -> list[Run]:
        return [r for r in self.runs if r.on_failing]

    @property
    def green(self) -> list[Run]:
        return [r for r in self.runs if not r.on_failing]


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


@dataclass
class Ledger:
    rows: list[dict]
    damaged: list[int]   # line numbers that are not a valid RunResult
    unfinished: bool     # the last line has no newline yet (still being written)
    unreadable: str | None = None


def read_runs(path: Path) -> Ledger:
    """Every line must be a valid RunResult, as witness/harness/store.py requires.
    A bad line is reported, never skipped silently. Only a last line without
    its newline is treated as a write in progress."""
    if not path.exists():
        return Ledger([], [], False)
    try:
        data = path.read_bytes()
    except OSError as error:
        return Ledger([], [], False, f"run_results.jsonl cannot be read: {error}")
    *lines, rest = data.split(b"\n")
    rows, damaged = [], []
    for number, line in enumerate(lines, start=1):
        try:
            rows.append(RunResult.model_validate_json(line).model_dump(mode="json"))
        except ValueError:
            damaged.append(number)
    return Ledger(rows, damaged, bool(rest.strip()))


WEB_LOG = "web-actions"  # the web UI's own audit log folder, not an investigation


def is_run_folder(path: Path) -> bool:
    """A folder the CLI wrote. An infra-rule triage writes no audit and no runs, only
    triage.json, prediction.json and the recipe, so triage.json counts too."""
    return path.is_dir() and path.name != WEB_LOG and any(
        (path / name).exists() for name in ("audit.jsonl", "run_results.jsonl", "triage.json"))


def list_folders(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted((p for p in root.iterdir() if is_run_folder(p)),
                  key=lambda p: p.name, reverse=True)


def _starts(commit: str, prefix: str | None) -> bool:
    return bool(prefix) and (commit.startswith(prefix) or prefix.startswith(commit))


def _classify(rows: list[dict], recipe: dict | None, red: str | None) -> list[Run]:
    """Name each failure as matching the original or not, from the recipe's
    per-commit, per-axis counts (the harness's own comparison). Where a cell
    mixes both kinds, or no recipe exists yet, failures stay 'unclear'."""
    counts = {}
    for c in (recipe or {}).get("counts", []):
        counts[(c["commit"], c["axis"])] = c
    runs = []
    for row in rows:
        sig = row.get("failure_signature") or {}
        frames = sig.get("frames") or []
        kind = {"passed": "pass", "skipped": "skipped", "error": "error",
                "timeout": "timeout"}.get(row["outcome"], "unclear")
        if row["outcome"] == "failed":
            cell = next((v for (commit, axis), v in counts.items()
                         if axis == row["axis"] and _starts(row["commit"], commit)), None)
            if cell:
                kinds = [k for k, key in (("same", "matching"), ("diff", "different"),
                                          ("unclear", "unclear")) if cell.get(key)]
                kind = kinds[0] if len(kinds) == 1 else "unclear"
        runs.append(Run(
            run_id=row["run_id"], commit=row["commit"], axis=row["axis"],
            attempt=row["attempt"], outcome=row["outcome"], kind=kind,
            duration_s=row.get("duration_s", 0.0), seed=row.get("seed"),
            workers=row.get("workers", 1), env=row.get("env") or {},
            order=row.get("order") or [], exit_status=row.get("exit_status"),
            output_tail=row.get("output_tail", ""),
            error_type=sig.get("error_type"),
            location=f"{frames[-1]['file']}:{frames[-1]['line']}" if frames else None,
            on_failing=_starts(row["commit"], red) if red else True,
        ))
    return runs


def _cell(runs: list[Run], axis: str, kind: str) -> int:
    return sum(1 for r in runs if r.axis == axis and r.kind == kind)


def deciding_rule(verdict: dict, inv: "Investigation") -> Rule:
    """Name the rule of witness/verdict.py that produced this saved verdict."""
    rules = inv.rules
    v = verdict["verdict"]
    missing = verdict.get("missing_evidence") or ""
    red, green = inv.red, inv.green
    if v == "infra":
        return Rule(1, "Infra signal", "The deterministic infra rule fired on the CI log, "
                    "so no rerun can make this a flake or a regression.",
                    [Condition("Deterministic infra rule fired", "yes", True)])
    if v == "flake":
        need = rules.get("stop_after_failures", 2)
        return Rule(3, "Reproduced flake", "The same failure was reproduced, the test "
                    "also passed under the same conditions, and the same failure "
                    "appears on the last good commit, so it was flaky before this change.", [
            Condition("Failed the same way on the failing commit",
                      f"{verdict['fail_count']} (needs {need})", verdict["fail_count"] >= need),
            Condition("Passed on the failing commit", str(verdict["pass_count"]),
                      verdict["pass_count"] >= 1),
            Condition("Same failure on the last good commit",
                      f"{sum(1 for r in green if r.kind == 'same')} of {len(green)}",
                      any(r.kind == "same" for r in green)),
        ])
    if v == "regression":
        runs_for = rules.get("axis_runs", {})
        alone, whole = _cell(red, "repeat", "same"), _cell(red, "isolation", "same")
        passes = sum(1 for r in green if r.outcome == "passed")
        etype = (inv.original_type or "").rsplit(".", 1)[-1]
        return Rule(4, "Regression", "It fails every time on this commit, alone and with "
                    "its file, and passes every time on the last good commit.", [
            Condition("Fails alone, same way", f"{alone} / {runs_for.get('repeat', '?')}",
                      alone >= runs_for.get("repeat", 10**6)),
            Condition("Fails with its file, same way",
                      f"{whole} / {runs_for.get('isolation', '?')}",
                      whole >= runs_for.get("isolation", 10**6)),
            Condition("Passes on the last good commit", f"{passes} / {len(green)}",
                      bool(green) and passes == len(green)),
            Condition("Error is not setup-like", etype or "not known",
                      bool(etype) and etype not in SETUP_ERRORS),
        ])
    if missing == NOT_REPRODUCED:
        n = len(red)
        return Rule(5, "No reproduction", f"The failure did not recur in {n} rerun{'s' if n != 1 else ''} "
                    "of the failing commit. Witness escalates to a person instead of calling it a flake.",
                    [Condition("What is missing", missing, None)])
    if missing.startswith(NOT_REPRODUCED + ";"):
        return Rule(2, "Failed differently", "A rerun failed in a different way from the "
                    "original, so Witness cannot say what this failure is.",
                    [Condition("What is missing", missing, None)])
    return Rule(5, "Not enough evidence", "No rule above was proven. Witness escalates "
                "to a person instead of guessing.",
                [Condition("What is missing", missing or "not stated", None)])


def load(folder: Path) -> Investigation:
    audit, problems = verify_audit(folder)
    by_kind: dict[str, AuditEntry] = {}
    for entry in audit:
        by_kind.setdefault(entry.kind, entry)
    start = by_kind.get("investigation_start")
    triage = by_kind.get("triage_start")
    plan = by_kind.get("plan")
    end = by_kind.get("investigation_end")
    details = start.details if start else {}

    summary = _json(folder / "investigation.json")
    recipe = _json(folder / "recipe.json")
    report = _json(folder / "agent_report.json")
    suspects = _json(folder / "suspects.json")
    triage_file = _json(folder / "triage.json")
    prediction = _json(folder / "prediction.json")
    if not isinstance(triage_file, dict):
        triage_file = None
    if not isinstance(prediction, dict):
        prediction = None

    try:
        rules = (summary or {}).get("rules") or load_rules(RULES_FILE).model_dump()
    except (OSError, ValueError):
        rules = {}

    red = details.get("commit") or (recipe or {}).get("commit")
    ledger = read_runs(folder / "run_results.jsonl")
    runs = _classify(ledger.rows, recipe, red)
    verdict = (report or {}).get("verdict") or (recipe or {}).get("verdict")
    missing_runs: list[str] = []
    if verdict:
        evidence = set(verdict.get("evidence") or [])
        for r in runs:
            r.evidence = r.run_id in evidence
        missing_runs = sorted(evidence - {r.run_id for r in runs})

    if summary or end or triage_file or (audit and all(x.kind == "action" for x in audit)):
        status = "finished"
    elif audit and audit[-1].kind not in CLOSING:
        status = "running"
    else:
        status = "incomplete"

    record = (triage_file or {}).get("record") or {}
    repo = details.get("repo") or (recipe or {}).get("repo") or record.get("repo")
    failure_id = (details.get("failure_id") or (triage.details.get("failure_id") if triage else None)
                  or (report or {}).get("failure_id") or (triage_file or {}).get("failure_id"))
    order = ((summary or {}).get("order") or (report or {}).get("order")
             or (plan.details.get("order") if plan else None) or list(AXES))

    inv = Investigation(
        folder=folder.name,
        failure_id=failure_id,
        test_id=details.get("test_id") or (report or {}).get("test_id")
        or (recipe or {}).get("test_id") or record.get("test_id"),
        repo=repo,
        commit=red,
        last_green=details.get("last_green_commit") or (recipe or {}).get("last_green_commit"),
        status=status,
        stop_reason=(summary or {}).get("stop_reason")
        or (end.details.get("stop_reason") if end else None),
        skipped_axes=(summary or {}).get("skipped_axes") or [],
        control_note=(summary or {}).get("control_note"),
        rules=rules,
        order=[a for a in order if a in AXES],
        order_source=plan.details.get("source") if plan else None,
        order_reason=plan.details.get("reason") if plan else None,
        decide=triage.details.get("decide") if triage else None,
        decide_conf=triage.details.get("decide_conf") if triage else None,
        llm=triage.details.get("llm") if triage else None,
        runs=runs,
        damaged_lines=ledger.damaged,
        unfinished_line=ledger.unfinished,
        runs_unreadable=ledger.unreadable,
        missing_evidence_runs=missing_runs,
        verdict=verdict,
        rule=None,
        outcome=(report or {}).get("outcome"),
        document=(report or {}).get("document"),
        expires=(report or {}).get("expires"),
        needs_approval=(report or {}).get("needs_approval"),
        recipe=recipe,
        suspects=suspects,
        audit=audit,
        audit_problems=problems,
        audit_closed=bool(audit) and audit[-1].kind in CLOSING,
        original_type=(recipe or {}).get("original_type"),
        original_location=(recipe or {}).get("original_location"),
        synthetic=bool(repo and repo.startswith("witness-demo/"))
        or bool(failure_id and failure_id.startswith(("DEMO-", "MOCK-"))),
        started=start.time if start else (audit[0].time if audit else None),
        ended=end.time if end else None,
        approvals=[e for e in audit if e.kind == "human_approval"],
        prs=[e for e in audit if e.kind == "pr_created"],
        explanation_source=(report or {}).get("explanation_source"),
        text_checks=[e for e in audit if e.kind == "text"],
        actions=[e for e in audit if e.kind == "action"],
        triage=triage_file,
        prediction=prediction,
    )
    if verdict:
        inv.rule = deciding_rule(verdict, inv)
    return inv
