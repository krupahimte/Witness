# Witness

**Witness proves whether a red CI test is a flake before anyone quarantines it.**

When a test fails in CI, teams often label it "flaky" and quarantine it to get
the build green. Sometimes the test was right, and a real bug ships. Witness
checks first. It uses small AI models on **SIE** to understand the failure and
plan an investigation. It then reruns only the failing test, in an isolated Git
worktree, under controlled settings. A deterministic rule engine turns that
evidence into one of four verdicts:

| Verdict | Meaning | Action |
|---|---|---|
| `flake` | The *same* failure was reproduced, and the test also passed under the same conditions | Quarantine PR with evidence and an expiry date |
| `regression` | It fails every time on this commit and passes on the last good commit | Escalate and point to suspect commits; never quarantine |
| `infra` | A deterministic infrastructure rule fired (network, registry, runner…) | Route away without reruns |
| `unknown` | Not enough evidence either way | Escalate to a person |

The headline metric is the **false-quarantine rate (FQR)**: how often a real bug
is quarantined as a flake. It is always shown next to the unknown rate, because
`unknown` is always allowed and never counted as a success.

## Core principle

> **SIE models propose. The harness decides. A person approves.**

1. **Models triage and route; they never issue a verdict.** SIE models read the
   failure, guess its category, find similar past failures and decide whether
   reruns are worth it. They change the *order* of the investigation, never its
   outcome.
2. **Only reproduction proves a flake.** The verdict engine
   (`witness/verdict.py`) is pure Python and never calls a model.
3. **A person approves** every externally visible action, such as a quarantine PR.

---

## SIE in Witness

SIE is the hosted inference service that runs every model Witness uses. Witness
calls it through `sie_sdk` **0.11.6**, using four SIE endpoints: **extract**,
**classify**, **encode** (embeddings) and **score** (reranking).

### Where each model is used

```text
  CI failure log (GitHub Actions, JUnit XML / pytest output)
        │
        ▼
  ① Regex redaction (code)
        │
        ▼
  ┌─────────────────────────────────────────────────────────────┐
  │ SIE  superlinked/pii-redact            [extract]            │
  │   Second PII pass: removes emails, IPs, IDs, names          │
  │   before any other model sees the log                       │
  └─────────────────────────────────────────────────────────────┘
        │
        ▼
  ② Parse JUnit / pytest output (code)
        │  only if code cannot parse the log
        ▼
  ┌─────────────────────────────────────────────────────────────┐
  │ SIE  fastino/gliner2-large-v1          [extract]            │
  │   Pulls test ID, error type and stack frames from messy     │
  │   logs (planned fallback)                                   │
  └─────────────────────────────────────────────────────────────┘
        │
        ▼  FailureRecord
  ③ Deterministic infra rule (code) ──► infra_signal
        │
        ▼
  ┌─────────────────────────────────────────────────────────────┐
  │ SIE  Qwen/Qwen3-Embedding-4B           [encode]             │
  │   Embeds the failure; finds and clusters similar past       │
  │   failures (history strictly before this failure only)      │
  │                         │                                   │
  │                         ▼                                   │
  │ SIE  Qwen/Qwen3-Reranker-0.6B          [score]              │
  │   Reranks those candidates ──► similar_past, cluster_id     │
  └─────────────────────────────────────────────────────────────┘
        │
        ▼
  ┌─────────────────────────────────────────────────────────────┐
  │ SIE  knowledgator/gliclass-instruct-large-v1.0  [classify]  │
  │   Zero-shot failure category ──► rerun axis order           │
  └─────────────────────────────────────────────────────────────┘
        │
        ▼
  ┌─────────────────────────────────────────────────────────────┐
  │ SIE  fastino/GLiNER2.5-Decide          [extract / decide]   │
  │   Route: infra | existing_quarantine | needs_reruns         │
  └─────────────────────────────────────────────────────────────┘
        │ needs_reruns + axis order
        ▼
  ④ Rerun harness + verdict engine (code, no models)
        │
        ▼
  ⑤ Human approval ──► quarantine PR or escalation
```

### Model summary

| Stage | SIE model | Endpoint | What Witness uses it for | Output |
|---|---|---|---|---|
| Privacy | `superlinked/pii-redact` | extract | Second PII pass over logs after regex redaction, before any other model | `log_redacted` |
| Parsing | `fastino/gliner2-large-v1` | extract | Pull fields from logs code cannot parse (planned fallback; today unparseable logs are blocked, not guessed) | `FailureRecord` fields |
| Retrieval | `Qwen/Qwen3-Embedding-4B` (dense, 2560 dims) | encode | Embed failures to find and cluster similar past failures | `cluster_id`, candidates |
| Retrieval | `Qwen/Qwen3-Reranker-0.6B` | score | Rerank the embedding candidates | `similar_past` |
| Triage | `knowledgator/gliclass-instruct-large-v1.0` | classify | Zero-shot category of the failure | `category_guess` → axis order |
| Routing | `fastino/GLiNER2.5-Decide` | extract | Decide whether reruns are needed | `decide`, `decide_conf` |
| Safety (planned) | Qwen3Guard | — | Second check on agent actions, after a hard command allowlist | allow / deny |

Model IDs live in the `models:` section of `rules.yaml`, never in code:

```yaml
models:
  pii: superlinked/pii-redact
  extract: fastino/gliner2-large-v1
  classify: knowledgator/gliclass-instruct-large-v1.0
  decide: fastino/GLiNER2.5-Decide
  embed: Qwen/Qwen3-Embedding-4B
  rerank: Qwen/Qwen3-Reranker-0.6B
```

### How the category steers the investigation

GLiClass is sent a plain-language phrase for each category. The winning category
only reorders the five rerun axes, so the most likely cause is tested first. Every
order still lists all five axes with the same run counts, so a wrong guess costs
time, never evidence.

| Category | Rerun order |
|---|---|
| `order_dependent` | shuffled_order, isolation, repeat, xdist, environment |
| `shared_state_pollution` | isolation, shuffled_order, repeat, xdist, environment |
| `timing_or_async` | repeat, xdist, environment, isolation, shuffled_order |
| `concurrency` | xdist, repeat, isolation, shuffled_order, environment |
| `randomness` | repeat, shuffled_order, isolation, xdist, environment |
| `time_or_timezone` | environment, repeat, isolation, shuffled_order, xdist |

### Guardrails around the models

- **No model verdicts.** A Decide route of `infra` is only a suggestion. Only the
  deterministic infra rule sets `infra_signal`, and only `infra_signal` gives an
  `infra` verdict.
- **Evidence for skips.** `existing_quarantine` needs real evidence, such as an
  existing skip marker; otherwise the route becomes `needs_reruns`.
- **Fail closed.** Every SIE response is validated: item counts and IDs, span
  offsets, allowed labels, finite scores. Any mismatch, missing key or network
  error raises `ModelUnavailable`, and Witness continues on the deterministic
  path.
- **Assertions survive redaction.** Numbers on assertion lines are kept, because
  failure matching depends on them.
- **The allowlist comes first.** A model approval never overrides an allowlist
  denial.

### Caching and cost control

- **Content-addressed cache.** Each call is cached by a SHA-256 of model,
  catalogue revision, task, exact input, parameters and redaction version. Cache
  files hold no log text. A replay hit costs zero credits.
- **Spending gate.** Live evaluation runs go through `eval/sie_budget.py`. Each
  request is first priced with SIE's `/v1/estimate` on the exact encoded payload,
  reserved against a credit and request ceiling, and refused if it would go over.
  Only the `/v1/extract/`, `/v1/encode/` and `/v1/score/` endpoints are allowed.
- **Secrets stay local.** API keys, cache, the spending ledger, raw logs and
  answer keys are kept outside the repository.

### Live SIE results so far

- **Spend:** a trial ceiling of 20 credits and 5 requests; **3 credits settled
  across 2 requests**.
- **`pii-redact`:** one live call worked, and repeating it hit the cache.
- **`GLiNER2.5-Decide`:** one live call on a real failure (C001) parsed correctly.
  It suggested `infra`, and the deterministic guard rejected it for lack of
  evidence, as designed.
- **Not yet run live:** GLiClass, the embedding model and the reranker. Their
  price quotes exceeded the trial budget, so they were blocked before dispatch.
  They are **unverified, not broken**.
- **Not yet measured:** SIE accuracy and cost savings.

See the [SIE credit receipt](eval/results/person-b-integration-v1/credit-usage.json).

---

## Verification harness

### The five rerun axes

| Axis | What changes | Catches | Runs |
|---|---|---|---|
| `repeat` | Same test and settings, several times | Timing, randomness, races | 6 |
| `environment` | `TZ` = UTC / Asia/Kolkata / America/New_York, `C.UTF-8` | Time and timezone dependence | 3 |
| `isolation` | Target's file only, target moved to the end | Shared state from other tests | 2 |
| `shuffled_order` | `pytest-randomly` order within the file | Order dependence | 5 |
| `xdist` | `pytest-xdist` workers | Concurrency | 4 |

The budget is 20 reruns per failure, plus up to 4 control runs on the last good
commit. The harness stops early once the verdict is final. Each run uses a fresh
worktree with Git hooks off, no downloads and a minimal environment. Each run
produces a `RunResult`, written to `runs/<time>-<id>/` before the next run starts.

### Verdict rules

- **flake:** at least 2 failures *matching* the original, plus either a pass and a
  matching failure under the exact same setting, or passes alone with repeated
  failures under one specific setting.
- **regression:** every run fails the same way on this commit (6 alone + 2 with
  its file), all 4 runs pass on the last good commit, and the error is not
  setup-like (`ImportError`, `OSError`, …).
- **unknown:** for example, a rerun that fails *differently* from the original.
- Past flakiness never decides a verdict.

Each investigation also writes a **reproduction recipe** (`recipe.md` /
`recipe.json`): copy-paste commands a reviewer can run to see the failure again.

### Architecture

```text
 CI failure ─► Ingest & redact ─► SIE triage ─► Rerun harness ─► Verdict ─► Human ─► PR / escalate
               (code + SIE PII)   (embed,        (worktrees,      (pure       approval
                                   rerank,        5 axes,          rules)
                                   classify,      budget)
                                   decide)
                                                      │
                                                      ▼
                                               runs/ evidence ─► Evaluation (eval/)
```

| Component | Files | Role |
|---|---|---|
| Shared contracts | `witness/schemas.py` | `FailureRecord`, `RunResult`, `Verdict` (strict, frozen) |
| Settings | `rules.yaml`, `witness/rules.py` | Budget, axes, expiry, allowlist, SIE model slots |
| Ingestion & redaction | `witness/ingestion/`, `witness/redaction.py`, `witness/extraction.py` | CI log → `FailureRecord` |
| Infra rule | `witness/infra.py` | Deterministic `infra_signal` |
| SIE layer | `witness/sie/` | Backend, validation, cache, PII pass |
| Triage & retrieval | `witness/triage_models.py`, `witness/retrieval.py`, `witness/recipe.py` | Category, route, similar failures, end-to-end triage |
| Runner | `witness/harness/runner.py`, `worktree.py`, `process.py`, `probe/` | Runs one test in a throwaway worktree |
| Axes & budget | `witness/harness/axes.py`, `budget.py` | Rerun plan and early stopping |
| Evidence store | `witness/harness/store.py` | Append-only runs, offline replay |
| Failure matching | `witness/signature.py` | Is a rerun's failure the same as the original? |
| Verdict engine | `witness/verdict.py` | Pure verdict rules |
| Recipes | `witness/repro.py` | Human-runnable reproduction steps |
| Evaluation | `eval/` | Scoring, baselines, ablation, reports, SIE spending gate |

---

## Evaluation

`eval/` measures Witness and is never imported by it; a test enforces this.

- **Tamper resistance:** frozen answer keys, commit-safe splits and SHA-256
  manifests, so results cannot be changed after scoring.
- **Baselines:** blanket quarantine, always escalate, retry up to 3 times,
  normalised exact match, and Witness replay.
- **Metrics:** FQR, unsafe release, unknown/escalation rate, flake and regression
  precision/recall, retrieval scores and Wilson intervals.
- **Planned ablation:** rerun-all vs LLM-only vs **SIE + targeted reruns**, per
  100 failures. It will measure reruns, CI minutes, SIE credits and wall time.

Current results ([`eval/results/STATUS.md`](eval/results/STATUS.md)):

| Experiment | Result |
|---|---|
| C001, a natural Freezegun failure | `unknown` / escalate; cause unresolved, so FQR is N/A |
| Controlled pilot (2 constructed regressions) | 1 of 2 unsafely quarantined (E102); fix in progress |
| Rerun cost on C001 | No-model and SIE-assisted 19 reruns, rerun-all 20; no AI saving shown yet |

More detail: [`eval/README.md`](eval/README.md).

## Getting started

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --locked
```

```powershell
uv run pytest
```

```powershell
uv run python -m eval --help
```

Check the published results offline (no SIE key needed):

```powershell
uv run python -m eval.publication --manifest eval/release/artifacts-v1.json
```

Make one live SIE check: a `pii-redact` call, then the same call again to verify
the cache.

```bash
SIE_API_KEY=... uv run --with sie-sdk==0.11.6 python -m witness.sie.check
```

The environment and timezone axes need Linux; on Windows they report `error`.

## Known limits

- **Not a full sandbox.** A test can still reach files and the network.
- **Library versions are not pinned per run.**
- **One unsafe quarantine.** The verdict engine currently quarantines one
  constructed intermittent regression (E102).
- **Live SIE is not yet in the CLI.** Live SIE is reached through the evaluation
  adapter in `eval/`, and the CLI does not select it yet.
- **Redaction gaps.** Some credential formats still get past redaction and are
  being fixed.
- **Not yet built:** the command allowlist, the Qwen3Guard gate, the audit log,
  agent orchestration, quarantine PR creation and suspect-commit attribution.
