# Witness: work split for Person B and Person C

The project is called **Witness**. The plan documents say "FlakeGuard"; read every `flakeguard …` command as `witness …`.

This file splits the old Person B's work (data, SIE and eval) between two people:

- **Person B, Triage and SIE:** decides which failures are worth proving.
- **Person C, Eval and Proof:** measures how good Witness is and assembles the evidence.

Person A (verification) is unchanged. A owns the harness, the verdict engine and reproduction recipes. In this plan A also owns the allowlist, Qwen3Guard, the audit log, the agent, the quarantine PR and attribution.

## Rules nobody breaks

1. **Only A's verdict engine (plain code) issues a verdict.** Models triage and route; they never decide flake, regression, infra or unknown.
2. **A flake must be reproduced.** `unknown` is always allowed.
3. **The headline number is the false-quarantine rate,** shown next to the unknown rate.
4. **Shared schemas change only through a PR the other side approves.** They live in `witness/schemas.py`.
5. **Never push to `main`.** Use feature branches and short PRs. Reviews: A reviews B, B reviews C, C reviews A.
6. **Mark mock data as mock.** Never present it as real output.

## What A already provides

All of this exists on the `person-a` branch and is tested on Windows and Ubuntu.

| What | Where | Use |
|---|---|---|
| Shared contracts | `witness/schemas.py` | `FailureRecord` (B produces), `RunResult`, `Verdict` |
| Verdict engine | `witness/verdict.py` → `verdict(record, results, rules)` | Pure function, so C's eval can replay saved runs with no reruns |
| Investigation | `witness/harness/store.py` → `record_investigation(root, record, rules, run, order)` | Runs up to 20 reruns and saves each `RunResult` before the next run starts |
| Saved runs | `load_results(run_dir)`, `replay_runner(results, failure_id)` | Replays cached runs for eval |
| Recipes | `witness/repro.py` → `build_recipe`, `store.write_recipe` | `recipe.md` and `recipe.json` per investigation |
| Settings | `rules.yaml` | B owns the `models:` lines; A owns the rest |
| Mock runs | `fixtures/run_results.jsonl` | 20 MOCK runs |
| Mock verdicts | `fixtures/verdicts.jsonl` | One per verdict. **Not written yet**; A adds it next, for C |

**Must-know details:**

**FailureRecord fields agreed with B:**
- `failed_at` (timezone-aware) is required.
- `error_type` is optional.
- `stack_frames` paths must be repo-relative, with `/`.
- `infra_signal` is B's deterministic rule. If it is true, the verdict is `infra`.

**Axis order:** the order of axes must list all five exactly once: `repeat`, `environment`, `isolation`, `shuffled_order`, `xdist`. B's category guess may only choose this order. Example: order-dependent → `shuffled_order` first.

**`witness/repro.py` is A's file.** The plan's `recipe.py`, the triage entry that decides whether to call the harness, is B's.

---

## Person B: Triage and SIE

**Owns:** `ingest/`, `recipe.py`, the SIE model lines in `rules.yaml`, `mcp_server.py`, the SIE cache, the IDoFT part of the gold set.
**Their number:** category accuracy for zero-shot vs fine-tuned vs a frontier model.
**Demo:** Case 3, an infra failure routed away without reruns.

### Order of work

1. **Tripwire (now, before anything else).**
   - Take 15 IDoFT Python entries from small repos. Check out each flaky commit and try to run the test.
   - Write a reproduced / not reproduced count to `eval/tripwire.csv`.
   - That count chooses the data rung: 8 or more, 3–7, or 0–2.
   - Also: sign up for SIE, pin v0.11.1, and make one pii-redact call and one gliner2 call on a real log line.
2. **Ingestion → FailureRecord.**
   - Pull logs with `gh run view --log-failed` from a 90-day window on the candidate repo.
   - Run pii-redact, then parse JUnit XML or pytest output with code. Use gliner2 only when parsing fails.
   - Fill every `FailureRecord` field, including `failed_at` and `error_type`.
   - Cache every SIE call by a hash of model + input, starting from the first call.
   - **Fri 10 pm checkpoint:** a real log becomes a valid `FailureRecord`.
3. **Infra rule.**
   - Use signature regexes (network, registry, runner) plus failures clustered in time across unrelated tests.
   - Sets `infra_signal`.
4. **Embedding and clustering, then a reranker for similar past failures.**
   - Fills `cluster_id` and `similar_past`.
   - Use only history from before `failed_at`.
5. **GLiClass zero-shot** for `category_guess` and `category_conf`.
6. **The Decide gate** fills `decide` and `decide_conf`.
   - It routes only: `infra`, `existing_quarantine` or `needs_reruns`.
   - It never grants a verdict.
7. **`recipe.py`, wired end to end with A.**
   - It calls A's `record_investigation` only for `needs_reruns`, passing an axis order chosen from `category_guess`.
   - Then it calls `verdict(...)` and A's `build_recipe`.
8. **Fine-tune GLiClass** on about 100 rows. Chart zero-shot vs fine-tuned vs a frontier LLM.
9. **The `llm_only` config** for C's 3-way ablation.
10. **Publish the fine-tuned model and dataset** in the repo with provenance. Write the "where SIE did not help" note.
11. **`mcp_server.py`.** Cut this first if time runs out.
12. **Voice the demo video.**

**Cut line if behind:** skip the fine-tune bar and show zero-shot vs frontier only, saying why openly.

---

## Person C: Eval and Proof

**Owns:** `eval/`, the regression set, the gold-set assembly, the ablation report, the numbers slide, the saved `runs/` evidence and the video edit.
**Their numbers:** false-quarantine rate, unknown rate, flake precision/recall, and the cost ablation. Also the regression set that A's attribution is scored on (hit@1 / hit@3).

### Order of work

1. **Onboard (first hour).**
   - Read the plan, `witness/schemas.py` and this file.
   - Clone the repo, run `uv sync`, and make one SIE call.
2. **Mine real regressions now. This is the biggest data risk.**
   - Find closed bug-fix PRs on the candidate repo; aim for 15 or more, each with a known fix commit.
   - For each, record the failing commit, the last good commit, the test ID and the fix commit.
   - A synthetic regression (reverting a fix) counts only if it is labelled synthetic.
3. **Eval runner skeleton.**
   - Replay `fixtures/run_results.jsonl` through `verdict(...)`. Read it with A's `load_results`; never rerun tests.
   - Print the false-quarantine rate, unknown rate and flake precision/recall.
   - **Fri 10 pm checkpoint:** the skeleton prints all three numbers from the mock fixtures, clearly marked MOCK.
4. **Gold set.**
   - Merge B's reproduced IDoFT entries with the flake labels from A's `witness detect`, plus the regression set.
   - Record provenance for every row: where it came from and who checked it.
5. **Hand-check 30 labels with B.** Split by commit, so no commit appears in both train and test.
6. **3-way ablation:** rerun-all vs `llm_only` vs SIE + targeted reruns.
   - Record CI minutes, ₹ and wall-clock time per 100 failures.
   - B supplies the `llm_only` and `sie` configs.
   - Charts go to `eval/report/` as PNGs.
7. **Final eval** on the held-out split with the final config, then the numbers slide.
8. **Evidence.** Keep one known-good `runs/<timestamp>/` folder per demo case, from A's real runs.
9. **Edit the demo video** (3 minutes or less, regression refusal first). Upload it and link it.

**Cut line if behind:** shrink the ablation from 3 bars to 2 (rerun-all vs SIE + targeted).

---

## Handoffs between the three of us

| From | To | What | When |
|---|---|---|---|
| B | A | Real `FailureRecord`s from the candidate repo | Fri 10 pm |
| B | all | Tripwire count, which picks the data rung | Now |
| A | C | `fixtures/verdicts.jsonl`, one per verdict | Next |
| A | C | Flake labels from `witness detect` on the candidate repo | Sat morning |
| A | C | Real `runs/` folders for the demo cases | Sat–Sun |
| C | A | Regression set (commits plus fix commits) for attribution hit@1/@3 | Sat afternoon |
| B | C | `llm_only` and `sie` configs | Sat evening |
| B + C | — | The 30 hand-checked labels | Sat evening |

**Sync:** 15 minutes at 1 pm and 10 pm every day.
**Deadline:** submit Monday 7 Dec before noon IST.
