"""Risks: the wrong commit is named first, a commit with no evidence is named
at all, later line shifts hide the culprit, importing a module makes every
function in it look "run", the reranker adds or drops a suspect, or
attribution touches the developer's checkout.

Real git and real coverage (a dev dependency) on small constructed repos.
MOCK: the reranker and the SIE client. These repos show the method works;
they are not a measured hit@k (that needs C's natural regression set).
"""

import json
import sys
from pathlib import Path

import pytest

from conftest import git, head
from witness.attribution import (
    Candidate, SieReranker, Target, attribute, main, parse_diff, rerank, symbol_at,
    symbol_ranges,
)
from witness.audit import AuditLog, load_audit
from witness.guard.allowlist import check
from witness.schemas import StackFrame
from witness.sie_chat import CreditBudget

SHOP = '''"""Shop."""
RATE = 1


def total(items):
    return sum(items)


def unrelated():
    return "x"
'''
TEST = "from shop import total\n\n\ndef test_total():\n    assert total([1, 2]) == 3\n"
FRAMES = (StackFrame(file="tests/test_shop.py", symbol="test_total", line=5),
          StackFrame(file="shop.py", symbol="total", line=6))
GIT = ["git", "-c", "core.hooksPath=/dev/null"]


def commit(repo, files, message):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)
    return head(repo)


@pytest.fixture
def history(git_repo):
    """green, then: README only, an unrun function, the culprit, a line shift (red)."""
    repo = git_repo
    c = {"green": commit(repo, {"shop.py": SHOP, "tests/test_shop.py": TEST,
                                "README.md": "shop\n"}, "start")}
    c["readme"] = commit(repo, {"README.md": "shop, now documented\n"}, "docs")
    c["unrun"] = commit(repo, {"shop.py": SHOP.replace('"x"', '"y"')}, "tweak unrelated")
    c["culprit"] = commit(repo, {"shop.py": SHOP.replace('"x"', '"y"').replace(
        "sum(items)", "sum(items) + 1")}, "change total")
    shifted = SHOP.replace('"x"', '"y"').replace("sum(items)", "sum(items) + 1").replace(
        "def total", "def tax(x):\n    return x * RATE\n\n\ndef total")
    c["red"] = commit(repo, {"shop.py": shifted}, "add tax above total")
    return repo, c


def target(c, frames=()):
    return Target("tests/test_shop.py::test_total", c["red"], c["green"],
                  "AssertionError: assert 4 == 3", tuple(frames))


def test_coverage_ranks_the_culprit_first_despite_decoys_and_line_shifts(history, rules,
                                                                          tmp_path):
    repo, c = history
    before = head(repo)
    log = AuditLog(tmp_path)
    found = attribute(repo, Path(sys.executable), target(c), rules, log)
    assert found.method == "coverage" and found.extra_runs == 1
    assert found.window == [c["red"], c["culprit"], c["unrun"], c["readme"]]
    assert [s.commit for s in found.suspects] == [c["culprit"], c["red"], c["unrun"]]
    assert found.suspects[0].symbol == "shop.py::total" and found.suspects[0].score == 1.0
    assert all(s.score == 0.3 for s in found.suspects[1:])  # same file, function not run
    assert c["readme"] not in [x.commit for x in found.candidates]  # no evidence, never named
    assert load_audit(tmp_path)[-1].kind == "attribution"
    assert head(repo) == before and git(repo, "status", "--porcelain") == ""


def test_without_coverage_the_stack_trace_stands_in(history, rules, tmp_path):
    repo, c = history
    missing = tmp_path / "no-env" / "python"  # cannot start: coverage records nothing
    found = attribute(repo, missing, target(c, FRAMES), rules)
    assert found.method == "stack_fallback" and "stack trace" in found.note
    assert found.suspects[0].commit == c["culprit"]
    assert found.suspects[0].score == 1.5  # ran it (per the stack) and in the stack


def test_no_stack_and_no_coverage_names_nobody(history, rules):
    repo, c = history
    found = attribute(repo, None, target(c), rules)
    assert (found.method, found.suspects) == ("none", [])


def test_a_window_with_no_evidence_names_nobody(git_repo, rules):
    repo = git_repo
    green = commit(repo, {"shop.py": SHOP, "tests/test_shop.py": TEST}, "start")
    red = commit(repo, {"README.md": "docs\n"}, "docs only")
    found = attribute(repo, Path(sys.executable),
                      Target("tests/test_shop.py::test_total", red, green, "x"), rules)
    assert found.suspects == [] and "no commit in the window changed code" in found.note


@pytest.mark.parametrize("green,limit,words", [
    (None, 50, "not known"),
    ("red", 50, "empty"),
    ("green", 2, "more than 2"),
])
def test_no_window_means_no_suspects(history, rules, green, limit, words):
    repo, c = history
    t = Target("tests/test_shop.py::test_total", c["red"], c.get(green), "x", FRAMES)
    found = attribute(repo, Path(sys.executable), t,
                      rules.model_copy(update={"attribution_max_commits": limit}))
    assert found.suspects == [] and words in found.note and found.extra_runs == 0


# ---- the pieces -------------------------------------------------------------------------


def test_diff_lines_on_the_new_side():
    diff = ("--- a/a.py\n+++ b/a.py\n@@ -3,0 +4,2 @@\n+x\n+y\n@@ -10 +12,0 @@\n-z\n"
            "--- a/old.py\n+++ /dev/null\n@@ -1,3 +0,0 @@\n"
            "--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1 @@\n+hi\n")
    assert parse_diff(diff) == {"a.py": [4, 5, 12], "old.py": [], "new.txt": [1]}


def test_a_def_line_run_at_import_does_not_count_for_the_function():
    source = "import x\n\n\n@deco\ndef f():\n    return 1\n\n\nclass C:\n    def g(self):\n        pass\n"
    ranges = symbol_ranges(source)
    assert symbol_at(ranges, 6) == "f" and symbol_at(ranges, 11) == "C.g"
    assert symbol_at(ranges, 5) == "f"                       # a changed signature is f's
    assert symbol_at(ranges, 5, executed=True) == "<module>"  # running it is not
    assert symbol_at(ranges, 4, executed=True) == "<module>"  # nor is the decorator
    assert symbol_at(ranges, 10, executed=True) == "<module>"
    assert symbol_ranges("def (:") is None
    nested = symbol_ranges("def outer():\n    def inner():\n        return 1\n    return inner\n")
    assert symbol_at(nested, 3) == "outer.inner" and symbol_at(nested, 4) == "outer"


class MockReranker:
    """MOCK reranker: fixed scores, or an error."""

    model = "mock/reranker"

    def __init__(self, scores=None, error=None):
        self.scores, self.error, self.calls = scores, error, []

    def score(self, query, items):
        self.calls.append((query, items))
        if self.error:
            raise self.error
        return self.scores or list(range(len(items)))  # the last item highest


def cands(*ids):
    return [Candidate(commit=i, subject=i, score=1.0, symbols=[f"a.py::{i}"], files=[],
                      in_stack=[]) for i in ids]


@pytest.mark.parametrize("reranker,order", [
    (MockReranker(), ["c", "b", "a"]),
    (MockReranker(error=TimeoutError("504")), ["a", "b", "c"]),
    (MockReranker(scores=[1.0]), ["a", "b", "c"]),           # wrong number of scores
    (MockReranker(scores=["x", "y", "z"]), ["a", "b", "c"]),  # not numbers
])
def test_reranker_only_reorders_and_any_failure_keeps_the_code_order(reranker, order):
    out, note = rerank(cands("a", "b", "c"), Target("t.py::t", "r", "g", "boom"), reranker)
    assert [c.commit for c in out] == order


def test_reranker_in_attribution_keeps_the_same_suspects(history, rules):
    repo, c = history
    plain = attribute(repo, Path(sys.executable), target(c), rules)
    found = attribute(repo, Path(sys.executable), target(c), rules, reranker=MockReranker())
    assert found.reranked and "reordered by mock/reranker" in found.note
    assert {s.commit for s in found.suspects} == {s.commit for s in plain.suspects}
    assert [s.commit for s in found.suspects] != [s.commit for s in plain.suspects]


class ScoreClient:
    """MOCK sie_sdk client.score()."""

    def __init__(self, charged=1, drop=False):
        self.charged, self.drop, self.calls = charged, drop, []

    def score(self, model, query, items):
        self.calls.append(items)
        entries = [{"item_id": i["id"], "score": float(n), "rank": 0} for n, i in enumerate(items)]
        return {"scores": entries[1:] if self.drop else entries,
                "request": {"credits_debited": self.charged}}


def test_sie_reranker_caches_checks_ids_and_stops_at_the_spend_limit(tmp_path):
    client, budget = ScoreClient(charged=3), CreditBudget(max_spend=4)
    sie = SieReranker(client, "Qwen/Qwen3-Reranker-0.6B", budget, tmp_path)
    assert sie.score("q", ["a", "b"]) == [0.0, 1.0]
    assert sie.score("q", ["a", "b"]) == [0.0, 1.0] and len(client.calls) == 1  # cached
    sie.score("q2", ["a"])                                                     # 6 >= 4
    with pytest.raises(RuntimeError, match="already charged 6 of 4"):
        sie.score("q3", ["a"])
    broken = SieReranker(ScoreClient(drop=True), "m", CreditBudget(10), tmp_path / "x")
    with pytest.raises(ValueError, match="exactly the items"):
        broken.score("q", ["a", "b"])


def test_eval_reports_hit_at_k_per_origin_and_says_when_nothing_is_natural(history, capsys,
                                                                            tmp_path):
    repo, c = history
    case = {"case_id": "K1", "origin": "constructed", "repo": str(repo),
            "test_id": "tests/test_shop.py::test_total", "red": c["red"], "green": c["green"],
            "culprit": c["culprit"]}
    cases = tmp_path / "cases.jsonl"
    cases.write_text(json.dumps(case) + "\n", encoding="utf-8")
    rules_file = Path(__file__).parents[1] / "rules.yaml"
    assert main(["eval", "--set", str(cases), "--rules", str(rules_file)]) == 0
    out = capsys.readouterr().out
    assert '"rank": 1' in out and "constructed: 1 case(s), hit@1 1/1, hit@3 1/1" in out
    assert "no natural cases" in out


# ---- D85: the commands are reads only --------------------------------------------------

SHA = "a" * 40


@pytest.mark.parametrize("argv", [
    [*GIT, "rev-list", "--first-parent", "--parents", "--max-count=51", f"{SHA}..{SHA}"],
    [*GIT, "diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv",
     "--no-renames", SHA, SHA],
    [*GIT, "show", "--no-textconv", f"{SHA}:src/shop.py"],
    [*GIT, "log", "-1", "--format=%s", SHA],
    ["/v/bin/python", "-m", "coverage", "run", "--data-file=/t/cov.data", "--source=.", "-m",
     "pytest", "-o", "addopts=", "-p", "no:cacheprovider", "-p", "no:randomly",
     "--rootdir=.", "tests/test_shop.py::test_total"],
    ["/v/bin/python", "-m", "coverage", "json", "--data-file=/t/cov.data", "-o",
     "/t/cov.json", "-q"],
])
def test_attribution_commands_are_allowed(argv):
    assert check(argv).allowed, check(argv)


@pytest.mark.parametrize("argv", [
    [*GIT, "show", "--no-textconv", f"{SHA}:--output=/etc/x"],
    [*GIT, "show", f"{SHA}:a.py"],                                   # textconv could run
    [*GIT, "diff", "--unified=0", "--no-color", "--no-renames", SHA, SHA],  # ext diff on
    [*GIT, "diff", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv",
     "--no-renames", SHA, SHA, "--output=/tmp/x"],
    ["/v/bin/python", "-m", "coverage", "run", "--data-file=/t/d", "--source=.", "-m",
     "pytest", "--rcfile=/evil"],
    ["/v/bin/python", "-m", "coverage", "erase"],
    ["/v/bin/python", "-m", "coverage", "run", "--data-file=/t/d", "--source=.", "evil.py"],
])
def test_other_coverage_and_git_commands_are_denied(argv):
    assert not check(argv).allowed, argv
