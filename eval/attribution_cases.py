"""Construct two five-commit attribution windows in real Freezegun.

Keep labels in an external private store. The histories contain a product fault
and a harmless edit in the same executed function, so newest-commit tie breaking
is a real distractor. These correlated development controls are not natural data.
"""

import argparse
import hashlib
import json
from pathlib import Path

from eval.contracts import Answer
from eval.controlled_cases import BASE, NODE, PRODUCT_LINE, execute, git
from eval.io import digest, write_jsonl


def commit(tree: Path, index: int) -> str:
    git(tree, "add", "freezegun/api.py", "README.rst")
    git(tree, "-c", "user.name=Witness controlled experiment", "-c", "user.email=controlled@example.invalid",
        "commit", "-m", f"Constructed development sequence step {index}")
    return git(tree, "rev-parse", "HEAD")


def build(repo: Path, python: Path, private: Path, inputs: Path) -> dict:
    repo, python, private, inputs = repo.resolve(), python.absolute(), private.resolve(), inputs.resolve()
    checkout = Path(__file__).resolve().parents[1]
    if private.is_relative_to(checkout) or private.is_relative_to(repo):
        raise ValueError("causal records and answers must be outside source checkouts")
    private.mkdir(parents=True, exist_ok=False)
    inputs.mkdir(parents=True, exist_ok=False)
    records, answers = [], []
    for name, culprit_step, distractor_step in (("M101", 2, 3), ("M102", 4, 2)):
        folder = private/name
        folder.mkdir()
        tree, evidence = folder/"candidate", folder/"evidence"
        evidence.mkdir()
        git(repo, "worktree", "add", "--detach", str(tree), BASE)
        test_hash = hashlib.sha256((tree/"tests/test_class_import.py").read_bytes()).hexdigest()
        parent = [execute(tree, python, evidence, f"parent-{i}") for i in (1, 2)]
        steps = []
        culprit = None
        for index in range(1, 6):
            product = tree/"freezegun/api.py"
            if index == culprit_step:
                source = product.read_text(encoding="utf-8")
                if source.count(PRODUCT_LINE) != 1:
                    raise ValueError("product fault site changed")
                product.write_text(source.replace(PRODUCT_LINE, "        datetime.datetime = real_datetime"), encoding="utf-8")
            elif index == distractor_step:
                source = product.read_text(encoding="utf-8")
                product.write_text(source.replace("        datetime.date = FakeDate",
                    "        # Keep the date mapping alongside the datetime mapping.\n        datetime.date = FakeDate"), encoding="utf-8")
            else:
                readme = tree/"README.rst"
                readme.write_text(readme.read_text(encoding="utf-8")+f"\n.. Development sequence note {index}.\n", encoding="utf-8")
            sha = commit(tree, index)
            if index == culprit_step:
                culprit = sha
            observation = execute(tree, python, evidence, f"step-{index}")
            steps.append(dict(commit=sha, index=index, observation=observation))
        red = steps[-1]["commit"]
        red_runs = [execute(tree, python, evidence, f"red-{i}") for i in (1, 2)]
        product = tree/"freezegun/api.py"
        defective = product.read_text(encoding="utf-8")
        restoration_site = "        # Change the modules\n        datetime.datetime = real_datetime"
        if defective.count(restoration_site) != 1:
            raise ValueError("cannot isolate the targeted restoration")
        product.write_text(defective.replace(restoration_site,
            "        # Change the modules\n"+PRODUCT_LINE), encoding="utf-8")
        restoration = git(tree, "diff", "--", "freezegun/api.py")
        (folder/"targeted-restoration.patch").write_text(restoration+"\n", encoding="utf-8")
        restored = [execute(tree, python, evidence, f"restored-{i}") for i in (1, 2)]
        git(tree, "checkout", "--", "freezegun/api.py")
        confirmed = execute(tree, python, evidence, "red-restored")
        test_unchanged = hashlib.sha256((tree/"tests/test_class_import.py").read_bytes()).hexdigest() == test_hash
        passed = (test_unchanged and all(r["outcome"] == "passed" for r in parent+restored)
                  and all(s["observation"]["outcome"] == ("passed" if s["index"] < culprit_step else "failed") for s in steps)
                  and all(r["outcome"] == "failed" for r in red_runs+[confirmed]))
        if not passed:
            raise ValueError("matched attribution controls failed; do not assign a culprit label")
        original = red_runs[0]
        proof = dict(case_id=name, origin="constructed", repo="spulec/freezegun", test_id=NODE,
            green=BASE, red=red, culprit_commit=culprit, culprit_step=culprit_step,
            distractor_step=distractor_step, window=steps, parent=parent, red_runs=red_runs,
            restored=restored, restored_red=confirmed, test_unchanged=test_unchanged,
            causal_check_passed=passed, original_failure=original,
            group_id="freezegun-five-commit-development-family")
        (folder/"causal-proof.json").write_text(json.dumps(proof, indent=2)+"\n", encoding="utf-8")
        public = inputs/name
        public.mkdir()
        git(tree, "bundle", "create", str(public/"history.bundle"), "HEAD", "^"+BASE)
        # Only execution identity and the green-to-red window are inference inputs.
        (public/"window.json").write_text(json.dumps(dict(case_id=name, origin="constructed",
            repo="spulec/freezegun", test_id=NODE, last_green_commit=BASE, red_commit=red,
            commits=[s["commit"] for s in steps], bundle_sha256=digest(public/"history.bundle"),
            scope="Five-commit constructed development history; not held-out."), indent=2)+"\n", encoding="utf-8")
        answers.append(Answer(failure_id=name, repo="spulec/freezegun", commit=red, test_id=NODE,
            truth="regression", origin="constructed", prior_flake_verified=True,
            group_id=proof["group_id"], split="development", review_status="verified",
            reviewer="matched-control-verifier-v2 (automated; human review pending)",
            evidence_ref=f"{name}/causal-proof.json", source_urls=[f"https://github.com/spulec/freezegun/blob/{BASE}/freezegun/api.py"],
            rationale="Unchanged test passes before a product-only intervention; later revisions fail; targeted restoration alone clears the failure, preserving distractors. Automated causal checks, not independent human adjudication.",
            cause_id="constructed-datetime-mapping", culprit_commit=culprit))
        records.append(proof)
        print(json.dumps(dict(case=name, window=5, cause_check=passed)), flush=True)
    write_jsonl(private/"answers.jsonl", answers)
    (private/"answers-before-inference.sha256").write_text(digest(private/"answers.jsonl")+"\n")
    (private/"manifest.json").write_text(json.dumps(records, indent=2)+"\n", encoding="utf-8")
    return {"cases": 2, "window_commits_per_case": 5, "independent_groups": 1,
            "verification": "automated matched controls", "human_review": "pending"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(build(args.repo, args.python, args.private, args.inputs)))
