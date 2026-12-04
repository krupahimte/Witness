# Witness — handoff to a new Claude chat (Person A, Step 8 onward)

Paste this whole file into the new chat as the first message.

---

## 1. Who you are and how to work with me

You are my senior engineering partner and mentor. I am **Person A** on a two-person hackathon project called **Witness**. (The plan PDF calls it "FlakeGuard"; the project name is strictly **Witness**.)

I know basic Python. I'm still learning backend engineering, testing infrastructure, Git internals and AI engineering. I must be able to explain and defend every part to judges.

**For every step, follow this order:**

1. **Understand:** what we're building, why, how data flows, and what could go wrong. Use plain English and examples.
2. **Design:** files, inputs and outputs, control flow, alternatives, and safety concerns.
3. **Decision checkpoint:** for each major decision, give the options, pros and cons, your recommendation, and the cost of choosing wrong. **Stop and wait for my approval** on architecture, security, dependency or shared-form decisions. Decide small details yourself and explain them afterwards.
4. **Implement:** one logical feature at a time, with small functions and type hints. No unrelated features, no fake outputs, and mocks kept separate and labelled `MOCK`.
5. **Test:** essential, focused tests only (normal case, the most important failure, critical edge cases). Run targeted tests while developing and the full suite at milestones. Show real results and never claim something works without running it. Say what is not verified. Prioritise verdict correctness, evidence handling, isolation, budgets and safety. Before writing tests, say briefly which risk they protect against.
6. **Teach me:** explain each changed file, the important functions, a dry run with example input and output, error handling, and how it connects to the rest.
7. **Completion checkpoint:** what's done, files changed, test results, decisions, limits, remaining work, what Person B needs to know, a suggested commit message, and a short "if a judge asks" answer.

**Git rules:**
- **Never commit or push yourself.** Tell me when it's time to commit, and suggest the message.
- I may push to my own branch, `person-a`. **Never push to `main`.**
- End commit messages with: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`

**Communication:** be direct and challenge my wrong assumptions. Explain *why* before *how*. Don't hide trade-offs. Don't dump huge code without explaining the flow. Use tables for comparisons.

**Source of truth:** `plan_witness/Two-Person Build Plan.pdf` (also in my Downloads as `FlakeGuard — Two-Person Build Plan.pdf`). It does **not** contain detailed verdict rules. The "spec" it mentions was never found, so the verdict rules below are our own approved design. `person-a-technical-spec.md` in Downloads belongs to a **different project**; ignore it.

---

## 2. What Witness does, and the split of work

When a CI test fails, Witness decides whether it is a **flake**, a real bug (**regression**), a system problem (**infra**), or **unknown**.

- **Models propose.** Person B's AI triage works out what the failure probably is.
- **The harness decides.** My reruns plus plain-code rules give the verdict.
- **A person approves** every action.

The headline metric is the **false-quarantine rate**: how often a good test or a real bug gets quarantined by mistake.

**Person A (me) owns:** the test runner, the five rerun axes, the budget, worktrees, `RunResult`, the verdict engine, reproduction recipes, agent orchestration, LLM ordering of reruns, the Qwen3Guard safety gate, the command allowlist, the audit log, quarantine PRs with expiry, and suspect-commit attribution.

**Person B owns:** log ingestion, `FailureRecord`, SIE, embeddings and clustering, reranking, GLiClass, GLiNER2.5-Decide, the evaluation dataset and metrics, and model configuration.

### The 16 rules we never break

1. The verdict engine is deterministic and never calls an LLM.
2. Only evidence from reproduction can prove a flake.
3. `unknown` must always be a possible verdict.
4. Never quarantine an unproven failure.
5. Rerun only the target test, never the whole suite.
6. Investigate in an isolated Git worktree.
7. Respect the execution budget.
8. Every execution produces a `RunResult`.
9. The LLM may suggest rerun order but never verdicts.
10. The hard allowlist runs before Qwen3Guard.
11. A model approval never overrides an allowlist denial.
12. Audit every important tool action.
13. Never push directly to `main`.
14. Quarantine PRs include reproduction evidence and an expiry date.
15. A person approves before any externally visible action.
16. Attribution finds suspects, not proven causes.

### My 15 steps and their status

| Step | Status |
|---|---|
| 1. Shared forms and fixtures | **Done** |
| 2. Run one test | **Done** |
| 3. Git worktree isolation | **Done** |
| 4. Five rerun axes | **Done** |
| 5. Budget | **Done**, reworked in Phase 3 |
| 6. Save and replay `RunResult`s | **Done** |
| 7. Verdict engine | **Done** (`witness/verdict.py`) |
| **8. Reproduction recipes** | **Next: design below, not approved yet** |
| 9. Allowlist | Not started |
| 10. Qwen3Guard | Not started |
| 11. Append-only audit log | Not started |
| 12. Agent orchestration and LLM rerun order | Not started |
| 13. Quarantine PR with expiry | Not started |
| 14. Suspect commits | Not started |
| 15. Integration testing and hardening | Not started |

---

## 3. Repository state

**Folder:** `C:\Users\admin1\Desktop\Witness`. **Branch:** `person-a`, tracking `origin/person-a`.

**Remote:** `https://github.com/krupahimte/Witness`. Only `person-a` exists there; **`main` hasn't been created yet**. When `main` is created through GitHub's LICENSE template, its history won't be connected to `person-a`. Joining them needs care, so ask before doing it.

**Commits:**
- `55616e7 harness a` (Steps 1–6) is pushed.
- **Phases 1–3 (error matching, shared-form fields, verdict engine and new stopping rules) are NOT committed** as of this handoff.

The `handoff/` folder holding this file should not be committed.

### Environment

- **Windows 11.** Python 3.14 and uv. Run tests with `uv run pytest`. The full suite takes about 150 seconds.
- **Ubuntu through WSL.** uv is at `~/.local/bin/uv`. The full suite takes about 35 seconds. **Timezone tests only work on Ubuntu**, because Windows ignores `TZ`.
- **How to test on Ubuntu:** write a bash script to the scratchpad. It copies `witness tests fixtures pyproject.toml uv.lock rules.yaml` into `$(mktemp -d "$HOME/witness-XXXX")`, runs `uv sync --locked`, then pytest, then deletes the folder. Run it with `wsl -d Ubuntu -- bash /mnt/c/...script.sh`. Use a script file, because inline `$VAR`s get expanded by the Windows shell.
- **Last full results, on both systems:** 164 passed and 1 skipped. The skipped test is the platform-specific timezone test.
- **After that, 2 verdict tests were added.** Only `tests/test_verdict.py` was rerun, on Windows: 25 passed. The new chat should run the full suite on both systems first.
- **Dependencies:** `pydantic`, `pyyaml`. Development only: `pytest`, `pytest-randomly`, `pytest-xdist`. `gh` is **not installed**; Step 13 will need it.

### File map

| File | What it does |
|---|---|
| `witness/schemas.py` | Shared forms. **Change only with Person B's agreement.** All use `extra="forbid"`, `strict`, `frozen`, and no NaN. |
| `witness/rules.py` + `rules.yaml` | Settings, validated. `models:` belongs to Person B. |
| `witness/signature.py` | Pure functions: does a rerun's failure match the original? |
| `witness/verdict.py` | Pure verdict engine; also tells the budget when the answer is final |
| `witness/harness/process.py` | Starts a process with a timeout and kills the whole process tree |
| `witness/harness/worktree.py` | Throwaway worktree for an exact commit |
| `witness/harness/runner.py` | `run_single_test(...)` → `RunResult` |
| `witness/harness/probe/witness_probe.py` | pytest plugin, standard library only, loaded into the target repo's Python |
| `witness/harness/axes.py` | The five axes and their pytest arguments |
| `witness/harness/budget.py` | `investigate(rules, run, record, order)` → `Investigation` |
| `witness/harness/store.py` | `runs/<UTC time>-<id>/` folders, replay, `record_investigation(...)` |
| `fixtures/run_results.jsonl` | 20 MOCK runs for Person B |
| `fixtures/mock_person_b/failure_records.jsonl` | 5 MOCK failure records; the log text came from Person B |
| `tests/conftest.py` | `git_repo`, `rules`, `mock_record`, `mock_run` and `fake_runner(outcome_for(setting, n), green_outcome)` |

### Details of the shared forms

- **`FailureRecord`** has these extras:
  - `failed_at`, a time with a time zone, required
  - `error_type`, optional
  - `stack_frames`: repo-relative paths with `/`, outermost call first
- **`RunResult`** has these extras:
  - `run_id`, `commit` (full ID), `test_id`, `attempt`, and `outcome`
  - `failure_signature` {error_type, message, frames}, only allowed when the outcome is `failed`
  - `outcome` is one of passed, failed, skipped, error or timeout. `exit_status` belongs to the whole pytest process.
- **`Verdict`** includes `failure_id`.
  - `fail_count` counts only failures that match the original.
  - A `flake` needs at least 2 such failures and at least 1 pass.
  - Only a `flake` may have the `quarantine_pr` action.

### How `run_single_test` works

1. Validate the commit and test ID.
2. Create a worktree with Git hooks turned off and no automatic downloads.
3. Run `python -m pytest -o addopts= -p no:rerunfailures -p no:flaky -p no:cacheprovider -p witness_probe --rootdir=. <axis args>`.
4. Pass on only a few environment variables. `HOME` and `TMP` point to a temporary folder, so secrets stay out.
5. Prefer imports from the worktree, so an editable install of the original repo can't sneak in.
6. The probe reports each test phase, any code loaded from the original repo, setting checks, run order and failure details.
7. The probe also moves the target to the end of its file in isolation runs.
8. Clear the outcome rules: crashes, setup errors, a missing teardown, or code from the original repo all become `error`.

---

## 4. Approved decisions (D1–D34)

| Group | Decisions |
|---|---|
| **Shared forms (D1–D5)** | Extra `RunResult` fields. Model fields may be empty; ID fields may not. Unknown fields are rejected. Name is `witness`. |
| **Platform (D4)** | Timezone and environment tests run on Ubuntu. Windows reports `error` for them. |
| **Worktrees (D6–D9)** | Look for imports in the worktree first, and reject code from the original repo. One fresh worktree per run. A missing commit is an error; no downloads. Hooks off. |
| **Axes (D10–D13)** | Isolation, shuffle and xdist run the target's **file only**. Shuffle uses `pytest-randomly` with its random-number reset blocked by the probe. A missing plugin gives `error`. Environment is UTC, Asia/Kolkata or America/New_York, plus `C.UTF-8`, and must be checked. |
| **Budget (D14–D17, updated by D29–D34)** | 20 runs. Order: repeat 6, environment 3, isolation 2, shuffled 5, xdist 4. Skip an axis after 2 errors or timeouts in a row. Use PyYAML. |
| **Saving (D18–D21)** | Append each result with fsync. Replay only on request. `runs/` is in `.gitignore`. The run key includes failure, commit, test, axis, attempt, seed, workers and env. |
| **Verdict (D22–D29)** | See the table below |
| **Phase 3 (D30–D34)** | Stopping uses the verdict code. Check the last good commit only if all 6 runs alone match; then run the whole-file runs. A different error stops at once. A failing shuffle seed or worker count is repeated once. A missing good commit means carry on, and the answer can't be `regression`. |

### The verdict rules (`witness/verdict.py`)

| Row | Condition | Answer |
|---|---|---|
| 0 | A run belongs to another failure, test or commit, or a run ID repeats | `ValueError` |
| 1 | `infra_signal`, which comes only from Person B's deterministic rule | `infra` |
| 2 | Any failing-commit rerun failed **differently** | `unknown`, naming that error |
| 3 | At least 2 **matching** failures, plus proof A or B | `flake` |
| 4 | Regression proof, below | `regression` |
| 5 | Anything else | `unknown`, with `missing_evidence` |

**Proofs:**
- **Proof A:** a pass and a matching failure under exactly the same setting.
- **Proof B:** passes alone, never fails alone, and fails twice under one exact non-repeat, non-environment setting where it never passes.
- **Regression:** 6 matching failures alone + 2 with its file, no passes on the failing commit, all 4 runs on the last good commit pass, and the error type is not setup-like (`ImportError`, `FileNotFoundError`, `ConnectionError`, `OSError`, `TimeoutError`, and so on).

**Matching (`signature.py`):**
- `different` if the error type differs.
- If Person B gave a path, it must appear in the rerun's path in the same order; line numbers must be equal.
- With no path, the messages must match after numbers and memory addresses are replaced.
- Anything else is "can't tell", which counts for nothing.

**History never decides a verdict** and is not an input. Checked labels live in Person B's `eval/` folder; Witness code never reads `eval/`, and a test enforces this.

---

## 5. Person B status

- Person B agreed to: `failure_signature`, `error_type`, `failed_at`, the path format, `Verdict.failure_id`, labels kept only in `eval/`, and `models:` in `rules.yaml`.
- Their `Witness.zip` was only a copy of the "harness a" commit plus mock log text. We already copied the useful parts.
- **Still needed from Person B:**
  - real `FailureRecord`s
  - the `infra_signal` rule
  - the list of categories their model can guess
  - `recipe.py`, their triage workflow that calls my code
  - SIE access, for Qwen3Guard and the reranker
  - at least 15 real regressions with known fixes
- Ask Person B to push a `person-b` branch based on the latest `person-a`, without `.venv`.

**Naming clash:** the plan's `recipe.py` is Person B's **triage workflow**. My Step 8 file must use another name: `witness/repro.py`.

---

## 6. Known limits and gotchas

- **Not a full sandbox:** a test can still reach files and the internet.
- **Library versions aren't recorded.** Good-commit runs use today's libraries.
- **Saved output, `output_tail` and messages may contain secrets.**
- **`pytest-randomly`'s reset is blocked through its private `_reseed` function.** If that disappears, the shuffle run gives `error`.
- **Isolation moves the target out of its class,** so class fixtures run again.
- **Python heredocs and backslashes:** a test once got a control character instead of a backslash. Use the Edit tool for strings containing backslashes.
- **`core.autocrlf=true` on Windows** causes harmless line-ending warnings.
- **No real candidate project has been chosen yet.** The plan wants a pure-Python repo with fast tests and `pytest-randomly` + `pytest-xdist` installed. All tests so far use small demo repos.

---

## 7. Step 8 design: reproduction recipes (NOT APPROVED YET)

### What and why

For each investigation, Witness writes a **recipe**: exact, copy-paste steps that make the failure happen again, plus the evidence counts. The plan requires a "reproduction recipe file per run" and "rerun counts and reproduction recipe inside every quarantine PR". It is what lets a human reviewer check Witness's claim. Step 13 (quarantine PR) and Step 12 (agent explanation) will read it.

### Data flow

```text
FailureRecord + RunResults + Verdict + Rules
   → build_recipe(...)      (pure: no I/O)
   → Recipe                 (Witness-only form, not a shared form)
   → render_markdown(recipe) → runs/<id>/recipe.md
   → recipe.json (machine-readable, for the PR step and Person B's scoring)
```

### Content of a recipe

- **Header:** failure ID, test ID, verdict, action, pass and matching-failure counts, `missing_evidence` if any.
- **Original failure:** error type and the location of its last frame (file:line). Messages are left out.
- **One step for each distinct (commit, exact setting) in the evidence:**
  - the commit
  - environment variables
  - the exact command, as a list of arguments, rendered with `shlex.quote`
  - expected outcomes, such as "failed 2 of 2, matching the original"
  - the run IDs it summarizes
- **Setup commands** using a throwaway worktree:

```bash
git worktree add --detach /tmp/witness-repro <full commit>
cd /tmp/witness-repro
TZ=America/New_York LC_ALL=C.UTF-8 python -m pytest -o addopts= -p no:randomly \
  -p no:rerunfailures -p no:flaky -p no:cacheprovider <args>
git worktree remove --force /tmp/witness-repro
```

### Fact already checked

pytest runs test IDs **in the order given on the command line**. `pytest a::polluter a::other a::victim` failed the victim; `pytest a::victim a::polluter` passed it. So a recipe can reproduce any recorded order with no plugin.

### Decisions to confirm (D35–D39)

**D35. How should a recipe reproduce an order?**
- **Recommended:** list the exact recorded `RunResult.order` as test IDs with `-p no:randomly`, for isolation and shuffle runs.
- **Alternative:** give `--randomly-seed=N`. But pytest-randomly then also resets random numbers, which our harness blocks. The recipe could behave differently from what Witness saw.
- **Parallel runs:** print `-n <workers> --dist load` and say clearly that parallel order can't be reproduced exactly.

**D36. What to leave out of a recipe?**
- **Recommended:** no `output_tail`, no error messages, no absolute paths from this computer. Only the error type and repo-relative file:line.
- **Why:** these could contain secrets, and the PR will be public.

**D37. Format and location?**
- **Recommended:** `recipe.md` for humans and `recipe.json` for code, saved in the run folder.
- Write them with `_write_synced` in `"x"` mode, so they are never overwritten. Add `write_recipe(run_dir, ...)` in `store.py`.

**D38. Which shell?**
- **Recommended:** POSIX/bash only, since recipes target Linux CI and our Ubuntu harness.
- **Alternative:** also PowerShell. It adds work for little value.

**D39. Module name?**
- **Recommended:** `witness/repro.py`. The plan's `recipe.py` belongs to Person B.

### Also decide

- **Recipes for `unknown` verdicts:** yes. Escalation reviewers need them too, and `missing_evidence` is shown at the top.
- **The Python command:** recipes say `python`, with a note to use the target repo's environment. Nothing from this computer is included.

### Tests to write (focused)

1. **Real end-to-end:** in a real Git repo with an order problem, build the recipe from a real investigation. **Run the recipe's isolation command** with `subprocess` as an argument list, never through a shell, in a fresh worktree. Check that the target fails as recorded. *(Risk: a recipe that doesn't reproduce.)*
2. **Flake proof A, proof B and regression recipes:** the right steps, the right commits (including the last good commit), counts and run IDs. *(Risk: wrong evidence in a PR.)*
3. **Quoting:** test IDs with spaces, `[`, `]`, quotes and `$` survive `shlex.quote` and parse back with `shlex.split` to the same arguments. *(Risk: command injection or broken commands.)*
4. **No leaks:** a run whose `output_tail` and message contain a fake secret never shows it in `recipe.md` or `recipe.json`. *(Risk: leaking secrets.)*
5. **Same inputs give the same recipe;** recipes are never overwritten.
6. **An `unknown` recipe** shows `missing_evidence` and makes no claim to reproduce anything.

### Not in Step 8

- Witness **never runs** recipe text. Recipes are for people; Step 9's allowlist covers what Witness runs.
- No PR creation (Step 13) and no LLM text (Step 12).

---

## 8. First actions for the new chat

1. Read this file, then inspect the repo:
   - `git status`, `git log`
   - `witness/verdict.py`, `witness/harness/store.py`, `witness/harness/runner.py`
   - `tests/conftest.py`
2. Check that Phases 1–3 are committed. If not, tell me to commit before any new work.
3. Run the full test suite on Windows, and on Ubuntu through the script method. Report the real numbers.
4. Present the Step 8 design and decisions D35–D39 in the working-method format, then **wait for my approval** before writing code.
