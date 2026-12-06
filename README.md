# Witness

**Witness proves whether a red CI test is a flake before anyone quarantines it.**

When a test fails in CI, teams often mark it "flaky" and quarantine it to get the
build green. Sometimes the test was right and a real bug ships. Witness checks
first. It reruns only the failing test, in an isolated Git worktree, under a set
of controlled settings, then a deterministic rule engine gives one of four
verdicts:

| Verdict | Meaning | Action |
|---|---|---|
| `flake` | The *same* failure was reproduced, and the test also passed under the same conditions | Open a quarantine PR with evidence and an expiry date |
| `regression` | It fails every time on this commit and passes on the last good commit | Escalate / attribute to suspect commits; never quarantine |
| `infra` | A deterministic infrastructure rule fired (network, registry, runner…) | Route away without reruns |
| `unknown` | Not enough evidence either way | Escalate to a person |

The headline metric is the **false-quarantine rate (FQR)**: how often a real bug
gets quarantined as a flake. It is always reported next to the unknown rate,
because answering `unknown` is always allowed and is never counted as a success.

> The plan documents call the project "FlakeGuard". The name is **Witness**.

## Core principle: models propose, the harness decides, a person approves

1. **Models triage and route; they never issue a verdict.** AI models (run on SIE)
   read the failure log, guess its likely category and decide whether reruns are
   worth it. They can change the *order* of reruns, never the outcome.
2. **Only reproduction proves a flake.** The verdict engine (`witness/verdict.py`)
   is plain, pure Python and never calls a model.
3. **A person approves** every externally visible action, such as a quarantine PR.

## Architecture

```text
                CI failure (GitHub Actions log, JUnit XML / pytest output)
                                     │
        ┌────────────────────────────▼─────────────────────────────┐
        │  Person B: INGEST + TRIAGE  (witness/ingestion, sie, ...) │
        │                                                           │
        │  1. Regex redaction  ──►  SIE pii-redact (2nd PII pass)   │
        │  2. Parse JUnit/pytest with code (unparseable → blocked;  │
        │     SIE GLiNER2 is the planned fallback)                  │
        │  3. Deterministic infra rule  ──► infra_signal            │
        │  4. SIE Qwen3 embedding + reranker ──► similar_past       │
        │     (history strictly before failed_at)                   │
        │  5. SIE GLiClass ──► category_guess ──► axis order        │
        │  6. SIE GLiNER2.5-Decide ──► route: infra /               │
        │     existing_quarantine / needs_reruns                    │
        │                                                           │
        │  Output: FailureRecord  (witness/schemas.py)              │
        └────────────────────────────┬─────────────────────────────┘
                                     │ needs_reruns + axis order
        ┌────────────────────────────▼─────────────────────────────┐
        │  Person A: VERIFY  (witness/harness, verdict, repro)      │
        │                                                           │
        │  Fresh git worktree per run, hooks off, no downloads      │
        │  Rerun ONLY the target test across 5 axes, budget = 20:   │
        │    repeat 6 · environment 3 · isolation 2 ·               │
        │    shuffled_order 5 · xdist 4  (+4 last-good controls)    │
        │  Every run ──► RunResult, fsynced to runs/<time>-<id>/    │
        │  verdict(record, results, rules)  — pure, no model        │
        │  build_recipe(...) ──► recipe.md / recipe.json            │
        └────────────────────────────┬─────────────────────────────┘
                                     │ Verdict + evidence
                     ┌───────────────▼────────────────┐
                     │ Human approval → quarantine PR  │
                     │ (with expiry) or escalation     │
                     └───────────────┬────────────────┘
                                     │ saved runs, predictions
        ┌────────────────────────────▼─────────────────────────────┐
        │  Person C: EVALUATE  (eval/)                              │
        │  Frozen answer keys, commit-safe splits, baselines,       │
        │  FQR / unknown / precision-recall, cost ablation, reports │
        └──────────────────────────────────────────────────────────┘
```

### Components

| Area | Owner | Files | Role |
|---|---|---|---|
| Shared contracts | A + B | `witness/schemas.py` | `FailureRecord`, `RunResult`, `Verdict` (strict, frozen, `extra="forbid"`) |
| Settings | A (B owns `models:`) | `rules.yaml`, `witness/rules.py` | Budget, axis order and runs, expiry, allowlist, model slots |
| Runner | A | `witness/harness/runner.py`, `process.py`, `worktree.py`, `probe/witness_probe.py` | Runs one test in a throwaway worktree with a pytest probe plugin |
| Rerun axes + budget | A | `witness/harness/axes.py`, `budget.py` | Five axes; stops early once the verdict is final |
| Storage / replay | A | `witness/harness/store.py` | Append-only `RunResult`s; replay saved runs without rerunning |
| Failure matching | A | `witness/signature.py` | Is a rerun's failure the *same* as the original? |
| Verdict engine | A | `witness/verdict.py` | Pure rules: infra → different error → flake → regression → unknown |
| Reproduction recipe | A | `witness/repro.py` | Copy-paste steps a reviewer can run to reproduce the evidence |
| Ingestion, redaction, infra rule | B | `witness/ingestion/`, `redaction.py`, `infra.py` (on `person-b`) | Log → `FailureRecord` |
| SIE layer | B | `witness/sie/` (on `person-b`) | Backend, response validation, cache, PII pass |
| Triage + retrieval | B | `witness/triage_models.py`, `retrieval.py`, `recipe.py` (on `person-b`) | Category, route, similar past failures, end-to-end triage |
| Evaluation | C | `eval/` | Scoring, baselines, ablation, reports, SIE spending cap |

### The five rerun axes

| Axis | What changes | Catches |
|---|---|---|
| `repeat` | Same test, same settings, several times | Timing, randomness, races |
| `environment` | `TZ` = UTC / Asia/Kolkata / America/New_York, `C.UTF-8` | Time and timezone dependence |
| `isolation` | Target's file only, target moved to the end | Shared state from other tests |
| `shuffled_order` | `pytest-randomly` order of the target's file | Order dependence |
| `xdist` | `pytest-xdist` workers | Concurrency |

The triage category only reorders these axes. Every order still lists all five,
so the model cannot skip evidence or change how many runs each axis gets.

### Verdict rules (summary)

- **flake**: at least 2 failures *matching* the original, plus either a pass and
  a matching failure under the exact same setting (proof A), or passes alone and
  repeated failures under one specific non-repeat setting (proof B).
- **regression**: 6 matching failures alone + 2 with its file, no passes on the
  failing commit, all 4 runs pass on the last good commit, and the error is not
  setup-like (`ImportError`, `OSError`, …).
- A rerun that fails **differently** gives `unknown`. History never decides a
  verdict.

## How we use SIE

SIE is the hosted inference service that runs the small, specialised models we
use for **triage**. It is called through `sie_sdk` **0.11.6**. Every call goes through a
`Backend` interface (`witness/sie/backend.py` on `person-b`). If the SDK, the API
key or a configured model is missing, calls raise `ModelUnavailable` and Witness
falls back to the deterministic path. **Nothing in the verdict depends on SIE.**

### Models

Model IDs live in the `models:` section of `rules.yaml`, never in code.

| Slot | Task | SIE model | What Witness uses it for | Feeds |
|---|---|---|---|---|
| `pii` | extract | `superlinked/pii-redact` | Second PII pass over logs, after regex redaction, before any other model sees the text | `log_redacted` |
| `extract` | extract | `fastino/gliner2-large-v1` | Planned fallback to pull fields from logs code cannot parse (today extraction is code-only and blocks instead of guessing) | `FailureRecord` fields |
| `classify` | classify | `knowledgator/gliclass-instruct-large-v1.0` | Zero-shot failure category (order-dependent, shared state, timing, concurrency, randomness, timezone…) | `category_guess` → rerun axis order |
| `decide` | decide | `fastino/GLiNER2.5-Decide` | Route: `infra`, `existing_quarantine` or `needs_reruns` | `decide`, `decide_conf` |
| `embed` | embed | `Qwen/Qwen3-Embedding-4B` (dense, 2560 dims) | Embed failures to find and cluster similar past failures | `cluster_id`, `similar_past` candidates |
| `rerank` | rerank | `Qwen/Qwen3-Reranker-0.6B` | Rerank the embedding candidates | `similar_past` |

Planned, not built yet: **Qwen3Guard** as a safety gate on agent actions (Person
A, Step 10). The hard command allowlist always runs first, and a model approval
never overrides an allowlist denial.

### Safety rules around the models

- `category_guess` only chooses the axis order.
- A `decide` route of `infra` is only a suggestion. Only the deterministic
  `witness.infra` rule sets `infra_signal`, and only `infra_signal` yields an
  `infra` verdict.
- `existing_quarantine` needs real evidence (for example an existing skip marker);
  otherwise it becomes `needs_reruns`.
- Every response is validated (counts, IDs, offsets, allowed labels, finite
  scores). Any mismatch fails closed as `ModelUnavailable`.
- Assertion numbers are kept by the PII pass, because signature matching needs them.

### Cache and cost control

- Every call is cached by a SHA-256 of model, catalogue revision, task, exact
  input, parameters and redaction version (`CachedBackend`). Cache files hold no
  input text. A replay hit costs no credits.
- Evaluation runs live SIE through a **spending gate** (`eval/sie_budget.py`):
  each request is quoted with `/v1/estimate` on the exact encoded payload,
  reserved against a credit and request ceiling, and refused if it would exceed
  it. Only `/v1/extract/`, `/v1/encode/` and `/v1/score/` are allowed.
- Keys, cache, spending ledger, raw logs and answer keys stay outside the repo.

### SIE status, honestly

Trial ceiling 20 credits / 5 requests. **3 credits settled across 2 requests**:
one `pii-redact` smoke call (cache hit verified on repeat) and one live `Decide`
call on the C001 input. Decide suggested `infra`, and the deterministic guard
correctly rejected it for lack of evidence. GLiClass, embedding and reranking
quotes were above the remaining budget and were blocked before dispatch, so they
are **unverified, not broken**. No SIE accuracy, cost saving or LLM-only
comparison is claimed yet. See
[`eval/results/person-b-integration-v1/credit-usage.json`](eval/results/person-b-integration-v1/credit-usage.json).

## Evaluation

`eval/` measures Witness without being imported by it (a test enforces that
Witness code never reads `eval/`).

- Strict episode, private answer and prediction formats; group and commit-safe
  splits; SHA-256 frozen manifests so results cannot be edited after scoring.
- Baselines: blanket quarantine, always escalate, retry (≤3), normalised exact
  match, and Witness replay through A's real verdict function.
- Metrics: FQR, unsafe release, unknown/escalation rate, flake and regression
  precision/recall, attribution hit@1/@3, retrieval scores, Wilson intervals.
- Planned ablation: **rerun-all** vs **LLM-only** vs **SIE + targeted reruns**,
  measuring reruns, CI minutes, credits and wall time per 100 failures.

Current results are in [`eval/results/STATUS.md`](eval/results/STATUS.md):

| Experiment | Result |
|---|---|
| C001 natural Freezegun failure | Unknown/escalate; cause unresolved, so FQR is N/A |
| Controlled development pilot (2 constructed regressions) | 1 of 2 regressions unsafely quarantined (E102); handed to A as a bug |
| Rerun cost on C001 | No-model and SIE-assisted both 19 reruns, rerun-all 20; **no AI saving shown** |

Full details and commands: [`eval/README.md`](eval/README.md).
Demo walkthrough: [`docs/person-c/DEMO.md`](docs/person-c/DEMO.md).

## Getting started

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --locked
uv run pytest
```

```powershell
uv run python -m eval --help
```

```powershell
uv run python -m eval.publication --manifest eval/release/artifacts-v1.json
```

The last command checks the published results offline and needs no SIE key.

To make a live SIE check (in Person B's checkout, with a funded key):

```bash
SIE_API_KEY=... uv run --with sie-sdk==0.11.6 python -m witness.sie.check
```

Environment and timezone axes need Linux; on Windows they report `error`.

## Repository and branches

| Branch | Contents |
|---|---|
| `person-a` | Harness, verdict engine, recipes, shared schemas (main branch) |
| `person-b` | Ingestion, redaction, infra rule, SIE layer, triage, retrieval, CLI |
| `person-c` | Evaluation, results, handoffs (this README) |

Shared schemas change only through a PR the other side approves. Nobody pushes
to `main`. Mock data is always labelled `MOCK`.

## Known limits

- Not a full sandbox: a test can still reach files and the network.
- Library versions are not pinned per run.
- The verdict engine currently quarantines one constructed intermittent
  regression (E102); see [`docs/person-c/TO_PERSON_A.md`](docs/person-c/TO_PERSON_A.md).
- Person B's CLI still builds `NullBackend`; live SIE is reached only through
  the evaluation adapter (`eval/person_b_entry.py`).
- Redaction gaps found by adversarial tests; see
  [`docs/person-c/TO_PERSON_B.md`](docs/person-c/TO_PERSON_B.md).
- Not yet built: allowlist, Qwen3Guard gate, audit log, agent orchestration,
  quarantine PR creation and suspect-commit attribution.
