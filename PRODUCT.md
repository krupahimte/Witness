# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Delegated (2026-12-06): the user left the choice to Claude. Choice: a Python-served web UI in `webui/`, beside the existing `witness/` package, run with `uv run python -m webui --runs runs/`. It uses only the standard library (`http.server`, server-rendered HTML, a little client-side JS, self-hosted fonts), so it adds no dependency and needs no lock change; FastAPI was the first idea and was dropped for that reason (2026-12-07). Why Python: the whole product is Python 3.11+ with pydantic schemas, the evidence lives on disk under `runs/`, and a hackathon timeline favours one language and no Node toolchain. The CLI remains the source of truth. The web UI reads run folders and, since 2026-12-07, can start the same CLI commands (an investigation, the demo build and cases) behind a per-start token, logging each as `person (web)`; approving and publishing stay CLI-only (D95).

## Users

1. **Primary: on-call developers and release engineers.** A CI test has just gone red. They must decide whether it is a flake, a real bug or an infrastructure problem, usually under time pressure and today by rerunning the job and quarantining without proof. In Witness they review a verdict, the rerun evidence behind it and the reproduction recipe, then approve or decline a quarantine PR or an escalation.
2. **Secondary: hackathon judges and other evaluators** (including Superlinked, which may republish the project as an example). They need to understand what Witness does, how SIE models are used, and what the evaluation does and does not show yet.

## Product Purpose

Witness proves whether a red CI test is a flake before anyone quarantines it. From a failed CI run (GitHub Actions log, JUnit XML or pytest output, failing commit, last good commit, failure history), SIE models redact, classify and route the failure; Witness then reruns only that test in an isolated Git worktree across five controlled axes and returns a `flake`, `regression`, `infra` or `unknown` verdict with a reproduction recipe. Only a reproduced flake becomes a human-approved quarantine PR with an expiry date.

Success means fewer real bugs quarantined as flakes, measured in evaluation by the false-quarantine rate (FQR) read together with the unknown rate, at lower cost than rerun-all or manual debugging.

## Positioning

Witness checks before it acts: a flake verdict requires reproduced, saved rerun evidence and a copy-paste recipe a human can re-run. "SIE models propose. The harness decides. A person approves." Models only reorder the investigation; a pure-Python rule engine issues verdicts; a person approves every externally visible action.

## Operating Context

- Triggered by a failing CI run; inputs are CI logs and test output plus Git history.
- Rerun axes: `repeat` (6), `environment` (3, Linux only), `isolation` (2), `shuffled_order` (5), `xdist` (4); budget of 20 reruns plus up to 4–6 control runs on the last good commit; early stop once the verdict is final.
- Evidence: each `RunResult` is written to `runs/<time>-<id>/` before the next run; each investigation writes `recipe.md` / `recipe.json`; regressions produce `suspects.json` (suspect commits, not proven causes).
- Actions: quarantine PR prepared locally (`python -m witness.pr prepare`) and published only with human approval; markers carry `until=` expiry and become visible as "expired quarantines" afterwards.
- Agent commands pass a hard allowlist first, then a Qwen3Guard check; a hash-chained audit log records attempts.
- Evaluation (`eval/`) uses frozen answer keys and baselines (blanket quarantine, retry, always escalate, rerun-all).

## Capabilities and Constraints

- Verdicts: `flake`, `regression`, `infra`, `unknown`. `unknown` is always allowed and never counted as success.
- Models never issue verdicts; an `infra` verdict comes only from the deterministic infra rule. Any SIE failure falls back to the deterministic path.
- Raw logs, API keys, the cache, the spending ledger and answer keys stay outside the repository; logs are redacted (regex, then SIE `pii-redact`) before any other model sees them.
- Out of scope for now: multi-repository runs, autonomous fixing of tests, Kubernetes reruns. A web UI was out of scope in the build plan; it is now in scope (2026-12-06).
- Not yet built: `python -m witness.pr expire`; the gliner2 parsing fallback.
- Undecided: `decide_threshold` in `rules.yaml`.

## Brand Commitments

- Name: **Witness**. Tagline in use: "Witness proves whether a red CI test is a flake before anyone quarantines it."
- Voice in the README: plain, precise, evidence-first, open about limits.
- SIE (Superlinked's hosted inference) is the named model layer. Superlinked has permission to republish the project as an example.

## Evidence on Hand

- `README.md`: product description, model table, verdict rules, evaluation status.
- `fixtures/run_results.jsonl`, `fixtures/mock_person_b/failure_records.jsonl`: sample records.
- `demo/make_demo.py`: a **synthetic** demo repo (regression, flake, blocked delete); its data must stay labelled synthetic.
- Current results (per README): C001 natural Freezegun failure → `unknown`; controlled pilot of 2 constructed regressions → 1 unsafely quarantined (E102), fix in progress; rerun cost on C001 shows no AI saving yet; SIE spend 3 credits over 2 requests.
- Absent, and not to be fabricated: SIE accuracy and cost-saving figures, live GLiClass/embedding/reranker results, a real infra demo case, customer testimonials or production users.

## Product Principles

1. **Proof before action.** Nothing is called a flake without reproduced, saved evidence a person can re-run.
2. **Models propose, the harness decides, a person approves.** The interface never presents a model output as a verdict, and never takes an external action without explicit approval.
3. **Unknown is honest, not failure.** Escalating is always acceptable; the cost of a false quarantine is higher than the cost of asking.
4. **Show the receipts.** Every verdict links to its runs, its recipe and the rule that fired; metrics carry their caveats.
5. **Say what is unverified.** Limits, synthetic data and unmeasured claims are labelled as such.

## Screen Rules

Binding for every screen (confirmed by the user, 2026-12-06):

1. Every verdict has a visible link to its supporting evidence.
2. Never visually imply that an LLM made the final verdict. The harness is responsible for classification.
3. Display `unknown` as a legitimate outcome, not an error or failure state.
4. Clearly distinguish verified evidence from unverified claims.
5. Human approval is visibly distinct from automated investigation and recommendations.
6. Never display fabricated accuracy, cost savings, testimonials or production metrics.
7. Show investigation status clearly, especially while reruns are still in progress.
8. Preserve the audit trail and make decision ownership visible.

Do not add mandatory metrics to a screen (for example FQR beside the unknown rate) without first checking that the underlying data exists and that the metric belongs on that screen.
