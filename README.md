<div align="center">

# 🔍 Witness

### Proves whether a red CI test is really a flake, *before* anyone quarantines it.

**SIE models propose · The harness decides · A person approves**

[![CI](https://github.com/krupahimte/Witness/actions/workflows/ci.yml/badge.svg)](https://github.com/krupahimte/Witness/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![SIE](https://img.shields.io/badge/inference-SIE%20·%20sie--sdk%200.11.6-7C3AED)
![Models](https://img.shields.io/badge/models-off%20by%20default-0EA5E9)
![License](https://img.shields.io/badge/license-MIT-22C55E)

</div>

---

| | |
|---|---|
| 🧑‍💻 **Workflow** | When a CI test fails, an **on-call developer or release engineer** decides whether it is flaky, a real bug or an infrastructure problem. Today they usually rerun the job, and if it goes green they mark the test "flaky" and quarantine it, **with no proof**. |
| 📥 **Input** | A failed CI run: **pytest JUnit XML** or **Test-flare JSON** reports, the CI log text, the failing commit, the last good commit and the test's earlier failure history. A public repo and commit can also be scanned directly. |
| ⚙️ **Action** | Witness redacts the log, and SIE models triage and route the failure. Witness then **reruns only that test** in a throwaway Git worktree across **five controlled axes**. It returns a `flake`, `regression`, `infra` or `unknown` verdict, plus a reproduction recipe and structured JSON. A reproduced flake becomes a **quarantine PR with a 14-day expiry**, opened only after a person approves it. A regression gets **ranked suspect commits** and an escalation. |
| ✅ **Proof** | Every verdict cites saved rerun evidence and comes with a **copy-paste recipe** a human can re-run. Every action is in a **hash-chained audit log**. We score Witness against frozen, private answer keys. The headline number is the **false-quarantine rate** (real bugs wrongly quarantined), always shown with the **unknown rate**. We also compare against blanket quarantine, retry ×3, exact match, always escalate and rerun-all. |

---

## 🧩 The problem

Flaky tests are everywhere, so teams learn a habit: rerun, and quarantine if it
goes green. The habit is dangerous. A test that fails only *sometimes* may be
catching a **real, intermittent bug**. Once it is quarantined as "the flaky one
again", that bug ships silently. The alternatives are rerunning the whole suite
or debugging by hand, and both burn CI minutes and engineer hours.

Witness never lets a test be quarantined on a hunch. **A flake must be
reproduced**: the same failure has to recur under controlled conditions, and
the test has to fail the same way on the last good commit too. If the evidence
is not there, Witness says `unknown` and asks a person instead of guessing.

| Verdict | When | What Witness does |
|---|---|---|
| 🟡 `flake` | Same failure reproduced at least twice, a pass under the same conditions, and the same failure on the last good commit | Proposes a quarantine PR with evidence and an expiry |
| 🔴 `regression` | Fails alone and with its file, never passes, and every run passes on the last good commit | **Refuses to quarantine**, ranks suspect commits and escalates |
| 🔵 `infra` | The deterministic infra rule fired (network, registry, runner) | Routes away without reruns |
| ⚪ `unknown` | Anything else, such as a rerun failing *differently* | Escalates to a person; never guesses |

---

## 🏗️ System architecture

```mermaid
flowchart TB
    subgraph IN["📥 1 · INPUT"]
        direction LR
        J["JUnit XML"] ~~~ T["Test-flare JSON"] ~~~ L["CI log text"] ~~~ S["witness scan<br/>owner/repo @ sha"]
    end

    subgraph PR["🛡️ 2 · INGEST & PROTECT"]
        direction LR
        ING["Ingest<br/>dedupe + provenance"] --> EXT["Extract<br/>FailureRecord"] --> RED["Regex<br/>redaction"] --> PII["🟣 pii-redact<br/>2nd PII pass"] --> INF{"Infra rule<br/>infra-v1"}
    end

    subgraph TR["🟣 3 · SIE TRIAGE · optional · proposes only"]
        direction LR
        EMB["Qwen3-Embedding-4B<br/>similar failures"] --> RR["Qwen3-Reranker-0.6B<br/>rerank"]
        CLS["GLiClass<br/>category → axis order"]
        DEC["GLiNER2.5-Decide<br/>route"]
        LLM["Qwen3.5-4B<br/>agent axis order"]
    end

    subgraph HA["🔁 4 · RERUN HARNESS · code only"]
        direction LR
        WT["Fresh git worktree<br/>pinned commit"] --> AX["5 axes · ≤ 20 reruns<br/>repeat · env · isolation<br/>shuffle · xdist"] --> CTL["Last-good-commit<br/>controls"] --> ST[("runs/<br/>evidence")]
    end

    subgraph DE["⚖️ 5 · DECIDE · pure function, no models"]
        direction LR
        SIG["signature.py<br/>same failure?"] --> VER{"verdict.py"}
    end

    subgraph AC["🚦 6 · ACT · a person approves"]
        direction LR
        FL["🟡 flake<br/>quarantine proposal"] --> HU(["👤 Person<br/>approves"]) --> QPR["Quarantine PR<br/>14-day expiry"]
        RG["🔴 regression<br/>suspect commits + escalate"]
        UK["⚪ unknown · 🔵 infra<br/>escalate"]
    end

    subgraph SF["🔒 SAFETY RAIL · every command & public text"]
        direction LR
        AL["1 · Hard allowlist"] --> QG["2 · Qwen3Guard-Gen-4B"] --> AU["3 · Hash-chained audit log"]
    end

    IN ==> PR ==> TR ==> HA ==> DE ==> AC
    AC -.- SF
    HA -.-> EV[["📊 eval/ · frozen answer keys · baselines · FQR"]]

    classDef sie fill:#EDE9FE,stroke:#7C3AED,stroke-width:2px,color:#3B0764
    classDef code fill:#E0F2FE,stroke:#0284C7,stroke-width:1.5px,color:#082F49
    classDef flake fill:#FEF9C3,stroke:#CA8A04,stroke-width:2px,color:#422006
    classDef reg fill:#FEE2E2,stroke:#DC2626,stroke-width:2px,color:#450A0A
    classDef neutral fill:#F1F5F9,stroke:#64748B,stroke-width:1.5px,color:#0F172A
    classDef human fill:#DCFCE7,stroke:#16A34A,stroke-width:2px,color:#052E16
    classDef safe fill:#FFEDD5,stroke:#EA580C,stroke-width:2px,color:#431407

    class PII,EMB,RR,CLS,DEC,LLM,QG sie
    class J,T,L,S,ING,EXT,RED,INF,WT,AX,CTL,SIG,VER code
    class FL flake
    class RG reg
    class UK,ST,EV neutral
    class HU,QPR human
    class AL,AU safe

    style TR fill:#F5F3FF,stroke:#7C3AED,stroke-width:2px,color:#3B0764
    style SF fill:#FFF7ED,stroke:#EA580C,stroke-width:2px,color:#431407
```

> 🟣 **Purple = SIE model** (optional, proposes only) · 🔵 **Blue = deterministic code** · 🟢 **Green = a person**.
> If the infra rule fires, Witness skips reruns and escalates. Remove every purple box and Witness still works: models are **off by default**, and any model failure falls back to the deterministic path.

### How a verdict is reached

```mermaid
flowchart TD
    A(["Saved RunResults<br/>+ FailureRecord"]) --> B{"Results from another<br/>test or commit?"}
    B -- yes --> X["❌ error"]
    B -- no --> C{"infra_signal<br/>from infra rule?"}
    C -- yes --> I["🔵 infra"]
    C -- no --> D{"Any rerun failed<br/><b>differently</b>?"}
    D -- yes --> U1["⚪ unknown"]
    D -- no --> E{"≥2 matching failures<br/>+ a pass under same setting<br/>+ same failure on last good commit?"}
    E -- yes --> F["🟡 flake"]
    E -- no --> G{"Fails alone & with file,<br/>never passes, last good<br/>commit passes, not a setup error?"}
    G -- yes --> R["🔴 regression"]
    G -- no --> U2["⚪ unknown"]

    classDef q fill:#E0F2FE,stroke:#0284C7,color:#082F49
    classDef flake fill:#FEF9C3,stroke:#CA8A04,stroke-width:2px,color:#422006
    classDef reg fill:#FEE2E2,stroke:#DC2626,stroke-width:2px,color:#450A0A
    classDef unk fill:#F1F5F9,stroke:#64748B,color:#0F172A
    classDef inf fill:#DBEAFE,stroke:#2563EB,stroke-width:2px,color:#172554
    class B,C,D,E,G q
    class F flake
    class R reg
    class U1,U2,X unk
    class I inf
```

`witness/verdict.py` is a **pure function**: no I/O, no models, and the same
inputs always give the same answer. Setup errors (`ImportError`, network errors,
missing files) can never prove a regression.

### Every command passes three safety layers

```mermaid
sequenceDiagram
    autonumber
    participant Ag as 🤖 Agent
    participant AL as 🛡️ Allowlist (code)
    participant QG as 🟣 Qwen3Guard (SIE)
    participant AU as 📜 Audit log
    participant P as 👤 Person
    Ag->>AL: run "rm tests/test_cache.py"?
    AL-->>AU: DENIED, recorded (hash-chained)
    Note over AL,QG: A model can never override an allowlist denial
    Ag->>AL: open quarantine PR?
    AL->>QG: allowed → check PR title/body
    QG-->>AU: safe, recorded
    AU->>P: prepare locally, wait for approval
    P-->>Ag: approve (CLI only, never the web UI)
```

---

## 🟣 How Witness uses SIE

Witness calls SIE through **`sie-sdk` 0.11.6** on five endpoints: **extract,
classify, encode, score and chat**. Every model **proposes**. None of them can
issue a verdict, set `infra_signal`, skip an axis or approve an action.

### Which model, where, and why

| Stage | SIE model | Endpoint | What it does in Witness | Code | Live status |
|---|---|---|---|---|---|
| 🛡️ Privacy | `superlinked/pii-redact` | extract | Second PII pass after regex redaction, before any other model sees the log. Keeps assertion numbers, because matching needs them | `witness/sie/pii.py` | ✅ 1 live call; the repeat hit the cache |
| 🚦 Routing | `fastino/GLiNER2.5-Decide` | extract | Route: `infra` / `existing_quarantine` / `needs_reruns`. Only a suggestion | `witness/triage_models.py` | ✅ 1 live call on C001. It suggested `infra`, and the deterministic rule **rejected** it as designed |
| 🏷️ Category | `knowledgator/gliclass-instruct-large-v1.0` | classify | Zero-shot failure category, which sets the rerun axis order | `witness/triage_models.py` | 🧪 Mock-tested; live quote exceeded the trial budget |
| 🔎 Retrieval | `Qwen/Qwen3-Embedding-4B` | encode | Finds similar past failures, using only history **before** this failure | `witness/retrieval.py` | 🧪 Mock-tested |
| 📊 Ranking | `Qwen/Qwen3-Reranker-0.6B` | score | Reorders retrieved failures and **suspect commits** after a regression | `witness/retrieval.py`, `witness/attribution.py` | 🧪 Mock-tested |
| 🤖 Agent | `Qwen/Qwen3.5-4B` | chat | Suggests the axis order; optionally drafts the explanation (`--llm-explain`) | `witness/agent_llm.py`, `witness/sie_chat.py` | ✅ 2 live calls. Axis order valid 2/2. Explanation made up facts 2/2, and code **rejected** both. About 10 credits per call |
| 🛡️ Guard | `Qwen/Qwen3Guard-Gen-4B` | chat | Safety gate on agent commands and on any text that goes public (PR bodies) | `witness/guard/sie_guard.py` | ✅ Live on one triage; 2–3 credits per check |
| 📝 Parsing | `fastino/gliner2-large-v1` | extract | Fallback for logs code cannot parse | *planned* | ⏳ Not built: unparseable logs are **blocked**, not guessed |

### How the category steers the investigation

The category only **reorders** the axes. Every order still lists all five axes
with the same run counts, so a wrong guess costs time, never evidence.

| Category | Rerun order |
|---|---|
| `order_dependent` | shuffled_order → isolation → repeat → xdist → environment |
| `shared_state_pollution` | isolation → shuffled_order → repeat → xdist → environment |
| `timing_or_async` | repeat → xdist → environment → isolation → shuffled_order |
| `concurrency` | xdist → repeat → isolation → shuffled_order → environment |
| `randomness` | repeat → shuffled_order → isolation → xdist → environment |
| `time_or_timezone` | environment → repeat → isolation → shuffled_order → xdist |

### Turning models on

Models are **off by default everywhere**. The committed `rules.yaml` ships with
`models: {}`, so the `sie_assisted` path takes the conservative route until you
opt in. Recommended slots:

```yaml
models:
  pii: superlinked/pii-redact
  extract: fastino/gliner2-large-v1
  classify: knowledgator/gliclass-instruct-large-v1.0
  decide: fastino/GLiNER2.5-Decide
  embed: Qwen/Qwen3-Embedding-4B
  rerank: Qwen/Qwen3-Reranker-0.6B
```

The agent and guard are switched on per command: `--llm sie`, `--rerank sie`,
`--guard sie`, `--agent-model Qwen/Qwen3.5-4B`.

### Guardrails around every SIE call

- ✅ **Validated responses.** Counts, IDs, span offsets, allowed labels and finite
  scores are all checked. Any mismatch fails closed, and Witness falls back to
  the deterministic path.
- 💾 **Content-addressed cache.** Calls are keyed by model, revision, task, exact
  input, parameters and redaction version. A repeated call costs **0 credits**,
  and cache files hold no log text.
- 💳 **Credit caps per run and per request.** `--max-spend` on the agent. The
  evaluation gate (`eval/sie_budget.py`) prices each request with
  `/v1/estimate` on the exact payload, reserves the credits and refuses anything
  over the ceiling.
- 🔐 **Keys stay local.** API keys, cache, ledgers and raw logs never enter Git.

---

## 🔁 The rerun harness

| Axis | Runs | What changes | Catches |
|---|---|---|---|
| `repeat` | 6 | Same test, alone, fixed order | Timing, randomness, races |
| `environment` | 3 | Timezone (UTC / Asia/Kolkata / America/New_York) and locale | Date and timezone bugs |
| `isolation` | 2 | Whole test file, normal order | Shared state |
| `shuffled_order` | 5 | Whole file, random order (`pytest-randomly` seeds) | Order dependence |
| `xdist` | 4 | Whole file in parallel, 2 or 4 workers | Concurrency |

**Budget:** at most **20 reruns** per failure, with early stopping once the
verdict is final. A flake needs **2 matching failures**. Control runs on the
last good commit: **6** for a flake, **4** for a regression. Every run uses a
fresh worktree, hooks off, a minimal environment and a pytest probe plugin. The
probe writes one JSON line per test phase, so evidence survives a crash. Every
process starts **through the allowlist** with a timeout, and its child processes
are killed afterwards.

---

## 📦 What is built

| Feature | Module | Highlights |
|---|---|---|
| Ingestion & extraction | `witness/ingestion/`, `extraction.py` | JUnit XML and Test-flare JSON → validated `FailureRecord`; unparseable input is **blocked, never guessed** |
| Redaction | `redaction.py`, `sie/pii.py` | Regex first, then SIE PII; assertion values kept |
| Infra rule | `infra.py`, `concurrent_io.py` | The **only** code that can set `infra_signal`; can be backed up by concurrent failures |
| Rerun harness | `harness/` | Worktrees, 5 axes, budget, crash-safe probe, replay of saved runs |
| Verdict engine | `signature.py`, `verdict.py` | Pure, deterministic; "same exception type" is never enough to match |
| Reproduction recipes | `repro.py` | `recipe.md` / `recipe.json`, with no local paths, safe for public PRs |
| Triage | `recipe.py`, `triage_models.py`, `retrieval.py` | `python -m witness triage --method no_model_triage \| sie_assisted \| rerun_all` |
| Agent | `agent.py`, `agent_llm.py` | Code runs every step. The LLM has no tools and can only suggest an order or draft text |
| Safety | `guard/allowlist.py`, `guard/sie_guard.py`, `audit.py` | Allowlist → Qwen3Guard → append-only, hash-chained audit log |
| Quarantine | `quarantine_plugin.py`, `quarantine_edit.py`, `pr.py` | `@pytest.mark.quarantined(until=…, issue=…)`; two-stage PR with a person in between |
| Attribution | `attribution.py` | After a regression: ranks up to 50 commits by code the failing test **actually ran** (coverage). Suspects, not proof |
| Repo scan | `scan/` | `python -m witness scan --repo owner/name --ref <sha>`: clone, install, test, triage, report |
| Web UI | `webui/` | Investigations, evidence grid, suspects with diffs, audit log, quarantines, live demo, allowlist checker |
| CI | `.github/workflows/` | Full test suite on Linux, a demo site on GitHub Pages, a manual "scan a repo" workflow |
| Evaluation | `eval/` | Frozen private answer keys, SHA-256 manifests, baselines, FQR, Wilson intervals. Witness never imports it |

---

## 📊 Results so far

From [`eval/results/STATUS.md`](eval/results/STATUS.md):

| Experiment | Result |
|---|---|
| **C001**, a natural Freezegun failure | `unknown` / escalate. The cause is not independently verified, so the FQR is N/A |
| **Controlled pilot**, 2 constructed regressions | Originally 1 unsafe quarantine (E102). **After the fix: E101 → regression/escalate, E102 → unknown/escalate. No unsafe quarantine** |
| **Attribution**, 2 constructed five-commit windows | hit@1 = 1/2, hit@3 = 2/2, with no models (not a general accuracy figure) |
| **Rerun cost** on C001 | No-model and SIE-assisted: 19 reruns each; rerun-all: 20. **No AI saving shown yet** |
| **Labels** | 15 natural candidates, 0 independently human-reviewed causes so far |
| **SIE spend** | Evaluation ledger: 3 credits / 2 requests against a ceiling of 20. Agent and guard checks were separate live calls |

We report what we have measured, and nothing more.

---

## 🌍 What already exists

The closest products are **flaky-test management tools** such as Trunk Flaky
Tests, BuildPulse, Datadog Test Optimization and Gradle Develocity, along with
retry plugins like `pytest-rerunfailures`. Chromium's in-house flake tooling
also reruns tests to find culprits.

| They do | Witness adds |
|---|---|
| Flag flakiness **statistically**, from pass/fail history or retries | **Proves** it by reproducing the *same* failure under controlled axes |
| Auto-quarantine or auto-retry once a test looks flaky | **Refuses** to quarantine when the last good commit passes, which signals a regression |
| Show dashboards | A copy-paste **reproduction recipe**, ranked **suspect commits** and a hash-chained **audit log** |
| Act automatically | A person approves every visible action, and quarantines **expire** after 14 days |

---

## 🚀 Getting started

Requires Python 3.11+ (3.12 recommended; SIE needs 3.12+) and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --locked
```

```powershell
uv run pytest
```

### Run the demo (offline, no API keys, no credits)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\demo.ps1
```

```bash
bash scripts/demo.sh
```

Then open **http://127.0.0.1:8765/**. The script replays the natural C001
failure and builds labelled **SYNTHETIC** cases:

| Case | What happens |
|---|---|
| **C001**, real Freezegun failure | Replay of the saved run. Result: `unknown` / escalate. Witness does not guess |
| **1 · Regression** | Fails every rerun and passes on the last good commit → **refuses to quarantine**; the culprit commit is ranked first, ahead of two decoys |
| **2 · Flake** | Fails about half the time on both commits → quarantine proposal and a local PR branch (nothing is pushed) |
| **4 · Blocked delete** | `rm tests/test_cache.py` is **denied by the allowlist** before any model is asked, and the attempt is audited |

### Scan a public repo

```powershell
uv run python -m witness scan --repo owner/name --ref <sha>
```

### Investigate one failure with the agent

```powershell
uv run python -m witness.agent triage --record failure.json --repo path\to\repo
```

Add `--llm sie --rerank sie` to opt in to SIE, with `--max-spend` as the credit cap.

### Live SIE check

```bash
SIE_API_KEY=... uv run --extra sie python -m witness.sie.check
```

This makes one `pii-redact` call, then repeats it to verify the cache.

### Verify the published results offline

```powershell
uv run python -m eval.publication --manifest eval/release/artifacts-v2.json
```

> The environment and timezone axes need Linux; on Windows they report `error`.
> Freezegun fails under Python 3.14, so use 3.12 on Windows.

---

## ⚠️ Honest limits

- **No measured SIE accuracy or cost saving yet.** GLiClass, the embedding model and the reranker are mock-tested only.
- **The infra demo case exists only as mock data.**
- **Some credential formats still get past redaction.**
- **Not a full sandbox.** A test can still reach files and the network, and library versions are not pinned per run.
- **Attribution gives suspects, not proof.**
- **Out of scope for now:** auto-fixing flaky tests, multi-repo runs and Kubernetes reruns.

---

<div align="center">

**MIT License** · Superlinked has permission to republish this project as an example.

</div>
