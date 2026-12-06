"""Step 14: suspect commits for a regression. Suspects, not proven causes (rule 16).

D79  Runs after the verdict engine said `regression`; the engine stays pure.
     Triage writes suspects.json and adds the suspects to its copy of the
     verdict; the audit log gets one `attribution` entry.
D80  The window: commits after the last green commit, up to and including the
     red one (`git rev-list --first-parent`); a merge is compared with its
     first parent. No last green commit, an empty window, or more than
     rules.attribution_max_commits commits: no suspects, and the note says why.
D81  The failing test runs once more at the red commit, in a throwaway
     worktree, under `coverage run --source=.`, with the repo's own Python.
     That is one run beyond the rerun budget, made only after a final
     regression verdict. If coverage is missing or fails, the stack frames of
     the original failure stand in for it (method `stack_fallback`).
D82  Matching is by function (`file::Class.function`), not line number: each
     commit's changed lines are mapped to functions in that commit's version
     of the file, and the executed lines to functions in the red version, so
     later edits that shift lines do not matter. Lines outside any function
     belong to `<module>`, which matches only as weakly as a file. A `def`
     line runs at import, so it never counts as running that function.
     Non-Python files match by file only.
D83  Score per commit: 1.0 per changed function the test ran, 0.3 per changed
     file the test ran with no function match, 0.5 extra per changed function
     in the stack trace. Ties go to the newer commit. Only commits with a
     score above 0 can be suspects; at most 3.
D84  An optional reranker (off by default) may only reorder those commits:
     it never adds or removes one. On any failure the code order stands.
D85  Every command is a read: allowlisted, nothing is written to the repo.
D86  python -m witness.attribution eval --set cases.jsonl prints hit@1 and
     hit@3 for each origin (natural / constructed) separately.
"""

import argparse
import ast
import hashlib
import json
import re
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Literal, Protocol

from witness.audit import AuditLog
from witness.harness.axes import repeat
from witness.harness.process import run_process
from witness.harness.runner import build_env
from witness.harness.worktree import WorktreeError, _git, open_worktree, resolve_commit
from witness.rules import Rules, load_rules
from witness.schemas import Contract, FailureRecord, NonEmpty, StackFrame, Suspect

SUSPECTS_FILE = "suspects.json"
TOP = 3
W_SYMBOL, W_FILE, W_STACK = 1.0, 0.3, 0.5
MODULE = "<module>"
COVERAGE_TIMEOUT_S = 600
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")

Method = Literal["coverage", "stack_fallback", "none"]
Symbol = tuple[str, str]  # (repo-relative file with '/', qualified name)


class Candidate(Contract):
    """One commit in the window that overlaps what the test ran."""

    commit: NonEmpty
    subject: str
    score: float
    symbols: list[str]      # changed functions the test ran, "file::name"
    files: list[str]        # changed files the test ran, with no function match
    in_stack: list[str]     # changed functions in the original stack trace


class Attribution(Contract):
    method: Method
    window: list[str]       # newest first
    suspects: list[Suspect]
    candidates: list[Candidate]
    note: str
    reranked: bool = False
    extra_runs: int = 0     # test runs beyond the rerun budget (the coverage run)


@dataclass(frozen=True)
class Target:
    test_id: str
    red: str
    green: str | None
    error: str
    frames: tuple[StackFrame, ...] = ()

    @classmethod
    def of(cls, record: FailureRecord) -> "Target":
        return cls(record.test_id, record.commit, record.last_green_commit,
                   record.error_signature, tuple(record.stack_frames))


class Reranker(Protocol):
    model: str

    def score(self, query: str, items: list[str]) -> list[float]: ...


# ---- D82: functions -------------------------------------------------------------------


Range = tuple[int, int, int, str]  # first line (decorators), first body line, last line, name


def symbol_ranges(source: str) -> list[Range] | None:
    """Every function's lines and qualified name; None if the file does not parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    out: list[Range] = []

    def visit(nodes: list[ast.stmt], prefix: str) -> None:
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = f"{prefix}{node.name}"
                if not isinstance(node, ast.ClassDef):
                    first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
                    out.append((first, node.body[0].lineno, node.end_lineno or node.lineno, name))
                visit(node.body, f"{name}.")

    visit(tree.body, "")
    return out


def symbol_at(ranges: list[Range], line: int, executed: bool = False) -> str:
    """The innermost function holding the line, or <module>.

    executed=True is for lines coverage saw run: a `def` line (and its
    decorators) runs when the code around it runs, as at import, not when
    the function is called, so it does not count for the function itself.
    """
    inside = [r for r in ranges if r[0] <= line <= r[2] and not (executed and line < r[1])]
    return max(inside, key=lambda r: r[0])[3] if inside else MODULE


def parse_diff(text: str) -> dict[str, list[int]]:
    """{file: changed lines on the new side}. A deleted file maps to []."""
    changed: dict[str, list[int]] = {}
    old: str | None = None
    path: str | None = None
    deleted = False
    for line in text.splitlines():
        if line.startswith("--- "):
            old = line[4:].rstrip("\t").removeprefix("a/")
        elif line.startswith("+++ "):
            new = line[4:].rstrip("\t")
            deleted = new == "/dev/null"
            path = old if deleted else new.removeprefix("b/")
            if not path or path.startswith('"'):  # git quotes odd names; skip them
                path = None
                continue
            changed.setdefault(path, [])
        elif path and not deleted and (m := HUNK.match(line)):
            start, count = int(m.group(1)), int(m.group(2) or 1)
            # A pure deletion (count 0) touches the line it follows.
            changed[path] += [max(start, 1)] if count == 0 else list(range(start, start + count))
    return changed


# ---- D80: the window -------------------------------------------------------------------


def commit_window(repo: Path, red: str, green: str, limit: int) -> list[tuple[str, str]] | str:
    """[(commit, first parent)] newest first, or why there is no window."""
    out = _git(repo, "rev-list", "--first-parent", "--parents", f"--max-count={limit + 1}",
               f"{green}..{red}")
    rows = [line.split() for line in out.splitlines() if line.strip()]
    if not rows:
        return "the window between the last green and the red commit is empty"
    if len(rows) > limit:
        return f"more than {limit} commits between the last green and the red commit"
    empty_tree = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    return [(row[0], row[1] if len(row) > 1 else empty_tree) for row in rows]


def changed_symbols(repo: Path, commit: str, parent: str) -> tuple[set[Symbol], set[str]]:
    diff = _git(repo, "diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv",
                "--no-renames", parent, commit)
    symbols: set[Symbol] = set()
    files: set[str] = set()
    for path, lines in parse_diff(diff).items():
        files.add(path)
        if not path.endswith(".py") or not lines:
            continue
        try:
            source = _git(repo, "show", "--no-textconv", f"{commit}:{path}")
        except WorktreeError:
            continue
        ranges = symbol_ranges(source)
        if ranges is not None:
            symbols |= {(path, symbol_at(ranges, n)) for n in lines}
    return symbols, files


# ---- D81: what the test ran ------------------------------------------------------------


def _relative(tree: Path, name: str) -> str | None:
    path = Path(name)
    if path.is_absolute():
        try:
            path = path.resolve().relative_to(tree.resolve())
        except ValueError:
            return None
    return PurePosixPath(*path.parts).as_posix()


def executed_from_coverage(tree: Path, report: dict[str, Any]) -> tuple[set[Symbol], set[str]]:
    symbols: set[Symbol] = set()
    files: set[str] = set()
    for name, data in report.get("files", {}).items():
        rel = _relative(tree, name)
        lines = data.get("executed_lines", [])
        if rel is None or not lines:
            continue
        files.add(rel)
        ranges = symbol_ranges((tree / rel).read_text("utf-8", errors="replace")) \
            if rel.endswith(".py") else None
        if ranges is not None:
            symbols |= {(rel, symbol_at(ranges, n, executed=True)) for n in lines}
    return symbols, files


def coverage_trace(repo: Path, python: Path, target: Target) -> tuple[set[Symbol], set[str]] | str:
    """Run the test once under coverage at the red commit. Symbols, or why not."""
    with open_worktree(repo, target.red) as tree, tempfile.TemporaryDirectory() as tmp:
        temp = Path(tmp)
        env = build_env(temp, tree.path, repo, repeat(), target.test_id)
        data, report = temp / "cov.data", temp / "cov.json"
        run = run_process([str(python), "-m", "coverage", "run", f"--data-file={data}",
                           "--source=.", "-m", "pytest", "-o", "addopts=", "-p",
                           "no:cacheprovider", "-p", "no:randomly", "--rootdir=.",
                           target.test_id], tree.path, env, COVERAGE_TIMEOUT_S, temp / "run.log")
        if not data.exists():
            return f"coverage did not record anything ({run.output_tail.strip()[-300:]!r})"
        done = run_process([str(python), "-m", "coverage", "json", f"--data-file={data}",
                            "-o", str(report), "-q"], tree.path, env, COVERAGE_TIMEOUT_S,
                           temp / "json.log")
        if done.exit_status != 0 or not report.exists():
            return f"coverage json failed ({done.output_tail.strip()[-300:]!r})"
        return executed_from_coverage(tree.path, json.loads(report.read_text("utf-8")))


def stack_symbols(target: Target) -> tuple[set[Symbol], set[str]]:
    return ({(f.file, f.symbol) for f in target.frames}, {f.file for f in target.frames})


# ---- D83, D84: scoring --------------------------------------------------------------------


def score_commit(commit: str, subject: str, changed: tuple[set[Symbol], set[str]],
                 ran: tuple[set[Symbol], set[str]], stack: set[Symbol]) -> Candidate:
    symbols, files = changed
    # A <module> match (imports, constants, blank lines between functions) is
    # as weak as a file match: importing a module runs all of its top level.
    hit = {s for s in symbols & ran[0] if s[1] != MODULE}
    hit_files = {f for f in files & ran[1] if not any(s[0] == f for s in hit)}
    in_stack = symbols & stack
    score = W_SYMBOL * len(hit) + W_FILE * len(hit_files) + W_STACK * len(in_stack)
    name = lambda s: f"{s[0]}::{s[1]}"  # noqa: E731
    return Candidate(commit=commit, subject=subject, score=round(score, 3),
                     symbols=sorted(map(name, hit)), files=sorted(hit_files),
                     in_stack=sorted(map(name, in_stack)))


def rerank(candidates: list[Candidate], target: Target,
           reranker: Reranker) -> tuple[list[Candidate], str]:
    """Reorder only; any failure keeps the code order."""
    query = f"Test {target.test_id} now fails with: {target.error[:500]}"
    items = [f"{c.subject}\nChanged and run by the test: "
             f"{', '.join(c.symbols + c.files) or 'none'}"[:1000] for c in candidates]
    try:
        scores = reranker.score(query, items)
        if len(scores) != len(candidates) or not all(isinstance(s, (int, float)) for s in scores):
            raise ValueError("one score per candidate expected")
    except Exception as error:
        return candidates, f"reranker not used ({type(error).__name__}: {str(error)[:200]})"
    order = sorted(range(len(candidates)), key=lambda i: -scores[i])  # stable on ties
    return [candidates[i] for i in order], f"reordered by {reranker.model}"


# ---- the whole step -----------------------------------------------------------------------


def _record(log: AuditLog | None, result: Attribution, target: Target) -> Attribution:
    if log is not None:
        names = ", ".join(f"{s.commit[:12]} ({s.symbol})" for s in result.suspects) or "none"
        log.record("attribution", "witness",
                   f"suspects for {target.test_id} by {result.method}: {names}",
                   json.loads(result.model_dump_json()))
    return result


def attribute(repo: Path, python: Path | None, target: Target, rules: Rules,
              log: AuditLog | None = None, reranker: Reranker | None = None) -> Attribution:
    def none(note: str, window: list[str] | None = None) -> Attribution:
        return _record(log, Attribution(method="none", window=window or [], suspects=[],
                                        candidates=[], note=note), target)

    if not target.green:
        return none("the last green commit is not known, so there is no window")
    try:
        red, green = resolve_commit(repo, target.red), resolve_commit(repo, target.green)
        window = commit_window(repo, red, green, rules.attribution_max_commits)
    except (WorktreeError, ValueError) as error:
        return none(f"the window could not be read: {error}")
    if isinstance(window, str):
        return none(window)
    commits = [c for c, _ in window]

    ran: tuple[set[Symbol], set[str]] | str = "no Python given for the coverage run"
    extra = 0
    if python is not None:
        try:
            ran, extra = coverage_trace(repo, python, target), 1
        except (WorktreeError, OSError, ValueError) as error:
            ran = f"coverage run failed: {error}"
    method: Method = "coverage"
    note = f"{len(commits)} commit(s) in the window; ranked by what the test ran"
    if isinstance(ran, str):
        method, note = "stack_fallback", f"{ran}; used the stack trace instead"
        ran = stack_symbols(target)
        if not ran[0] and not ran[1]:
            return _record(log, Attribution(method="none", window=commits, suspects=[],
                                            candidates=[], note=f"{note}, which is empty",
                                            extra_runs=extra), target)
    stack = stack_symbols(target)[0]
    scored = [score_commit(c, _git(repo, "log", "-1", "--format=%s", c),
                           changed_symbols(repo, c, parent), ran, stack)
              for c, parent in window]
    found = [c for c in scored if c.score > 0]  # newest first, so ties go to the newer
    found.sort(key=lambda c: -c.score)
    reranked = False
    if reranker is not None and len(found) > 1:
        found, rnote = rerank(found, target, reranker)
        reranked = rnote.startswith("reordered")
        note = f"{note}; {rnote}"
    if not found:
        note += "; no commit in the window changed code the test ran"
    suspects = [Suspect(commit=c.commit, symbol=(c.symbols + c.in_stack + c.files)[0],
                        score=c.score) for c in found[:TOP]]
    return _record(log, Attribution(method=method, window=commits, suspects=suspects,
                                    candidates=found, note=note, reranked=reranked,
                                    extra_runs=extra), target)


# ---- D84: the SIE reranker (off by default; mock-tested only) --------------------------------


class SieReranker:
    """client.score() on the `rerank` model. Cached by input; shares a spend limit.

    The response shape (scores[{item_id, score}]) is from the SDK source only:
    no live reply has been seen yet.
    """

    def __init__(self, client: Any, model: str, budget: Any, cache_dir: Path) -> None:
        self.client, self.model, self.budget, self.cache_dir = client, model, budget, cache_dir

    def score(self, query: str, items: list[str]) -> list[float]:
        key = hashlib.sha256(json.dumps({"model": self.model, "query": query, "items": items},
                                        sort_keys=True).encode("utf-8")).hexdigest()
        cached = self.cache_dir / f"{key}.json"
        if cached.exists():
            return json.loads(cached.read_text("utf-8"))["scores"]
        if self.budget.spent >= self.budget.max_spend:
            raise RuntimeError(f"already charged {self.budget.spent} of {self.budget.max_spend}")
        ids = [f"c{n}" for n in range(len(items))]
        reply = self.client.score(self.model, {"text": query},
                                  [{"id": i, "text": t} for i, t in zip(ids, items)])
        self.budget.live_calls += 1
        self.budget.spent += int(reply.get("request", {}).get("credits_debited") or 0)
        by_id = {e["item_id"]: float(e["score"]) for e in reply["scores"]}
        if set(by_id) != set(ids):
            raise ValueError("the reply does not score exactly the items sent")
        scores = [by_id[i] for i in ids]
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps({"model": self.model, "scores": scores}), "utf-8")
        return scores


# ---- D86: hit@1 / hit@3 ------------------------------------------------------------------------


class Case(Contract):
    case_id: NonEmpty
    origin: Literal["natural", "constructed"]
    repo: NonEmpty
    test_id: NonEmpty
    red: NonEmpty
    green: NonEmpty
    culprit: NonEmpty
    error: str = ""


def evaluate(cases: Sequence[Case], rules: Rules, python: Path | None) -> dict[str, Any]:
    rows, totals = [], {}
    for case in cases:
        repo = Path(case.repo)
        result = attribute(repo, python, Target(case.test_id, case.red, case.green, case.error),
                           rules)
        try:
            culprit = resolve_commit(repo, case.culprit)
        except (WorktreeError, ValueError):
            culprit = case.culprit
        ranked = [s.commit for s in result.suspects]
        rank = ranked.index(culprit) + 1 if culprit in ranked else None
        rows.append({"case_id": case.case_id, "origin": case.origin, "rank": rank,
                     "method": result.method, "window": len(result.window), "note": result.note})
        t = totals.setdefault(case.origin, {"cases": 0, "hit@1": 0, "hit@3": 0})
        t["cases"] += 1
        t["hit@1"] += rank == 1
        t["hit@3"] += rank is not None and rank <= 3
    return {"cases": rows, "by_origin": totals}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m witness.attribution")
    sub = parser.add_subparsers(dest="command", required=True)
    ev = sub.add_parser("eval", help="hit@1 and hit@3 on a set of known regressions")
    ev.add_argument("--set", type=Path, required=True, help="one Case as JSON per line")
    ev.add_argument("--rules", type=Path, default=Path("rules.yaml"))
    ev.add_argument("--python", type=Path, default=Path(sys.executable),
                    help="the target repo's Python, with coverage installed")
    options = parser.parse_args(argv)
    cases = [Case.model_validate_json(line) for line in
             options.set.read_text("utf-8").splitlines() if line.strip()]
    result = evaluate(cases, load_rules(options.rules), options.python)
    for row in result["cases"]:
        print(json.dumps(row))
    for origin, t in sorted(result["by_origin"].items()):
        print(f"{origin}: {t['cases']} case(s), hit@1 {t['hit@1']}/{t['cases']}, "
              f"hit@3 {t['hit@3']}/{t['cases']}")
    if "natural" not in result["by_origin"]:
        print("no natural cases: these numbers show the method works, not how well it works")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
