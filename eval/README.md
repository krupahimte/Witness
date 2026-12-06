# Person C: evidence and evaluation

This branch adds offline evaluation alongside A's execution/verdict code and B's
triage work. It does not change their schemas, rules, harness or model pipeline.
It starts at `51132d2239298b08b32ce6e7eeb7f4bf5d597863` on `person-a`, because that
commit contains the current verdict engine and shared contracts. The older
`person-b` branch does not contain those interfaces. No branches were merged.

## What is runnable

- Strict episode, private answer, prediction, cost and same-cause pair formats.
- Group/commit-safe splits and content hashes for frozen manifests/predictions.
- Four declared baselines and an adapter to **A's real verdict function**.
- False-quarantine rate (FQR), unsafe release, unknown/escalation rates,
  regression/flake precision and recall, attribution hits and retrieval scores.
- Aggregate CSV tables, natural/constructed strata, PNG confusion matrices and
  a risk-versus-escalation plot. Unknown is a separate predicted column.
- A real 15-entry Freezegun probe register, one reproducible historical failure,
  and an actual fresh-worktree integration probe with A's harness.

No SIE pipeline was invented. Replay is not fresh inference; its speed is not a
latency benchmark. No independently reviewed regression set exists yet, so
**there is no real FQR result or measured SIE cost saving to publish**. The toy
demonstration is labelled automatically and cannot mix with real episodes.

## Environment and checks

From the repository root, with Python 3.11+ and uv:

```powershell
uv sync --locked
uv run python -m pytest -q tests/test_eval.py tests/test_eval_retrieval.py tests/test_eval_pilot.py
uv run python -m eval --help
```

Core evaluation adds no dependencies to the shared project. For PNG reports use
the optional pinned renderer; it does not modify `pyproject.toml` or `uv.lock`:

```powershell
uv run --with-requirements eval/requirements.txt python -m pytest -q tests/test_eval_reporting.py
uv run --with-requirements eval/requirements.txt python -m eval.toy_demo --output runs/eval/toy-new --private ../witness-private/toy-new
```

Both output directories must be new. Reusing a prediction/report path fails
instead of silently replacing frozen results. Toy data uses `TOY-*` IDs and
`example.invalid` provenance, and is never real evidence.

## Separate inference from scoring

Keep the answer key, later fixes, reviewer notes and split manifest in an
external private directory. Do not send that directory, this developer demo,
the catalogue, or case-study explanations to an inference agent. This is an
operational separation, not an operating-system sandbox. A blind runner should
receive only the approved input files and code it needs, in a separate checkout.
Public demonstration cases must not later be called blind held-out cases.

1. Independently review episodes and their control/trigger/fix evidence. Use
   `Answer` in `eval/contracts.py` for private rows. Full 40-character commits,
   exact parameter IDs, source URLs, rationale and a reviewer are required.
   Pending and unresolved labels never enter verified-cause denominators.
2. Set `group_id` to the underlying incident/cause and its variants, not a run.
   Assign splits **before** forming pairs or tuning a threshold:

```powershell
uv run python -m eval split --answers ../witness-private/answers-unsplit.jsonl --seed witness-pilot-v1 --output ../witness-private/answers.jsonl
```

   Groups connected by a common repository/commit stay together. Split
   assignment is deterministic and independent of truth/predictions. It can
   yield an empty split on a small pilot; do not move cases after seeing output.
3. Hand B only `Observation` rows for the selected split. An observation holds
   the current `FailureRecord`, historical observations and optional saved
   `RunResult`s. Private answer fields are forbidden. `historically_flaky` must
   be established from information available before the current failure.
   Eligible history must have both `observed_at` and `verified_at` strictly
   before `FailureRecord.failed_at`, with the same repository and full test ID.
4. Generate and freeze one method's predictions without reading the answer key:

```powershell
uv run python -m eval predict --inputs runs/eval/inputs/test.jsonl --method always_escalate --output runs/eval/predictions/escalate.jsonl
uv run python -m eval predict --inputs runs/eval/inputs/test.jsonl --method retry --retry-cap 3 --output runs/eval/predictions/retry.jsonl
uv run python -m eval predict --inputs runs/eval/inputs/test.jsonl --method witness_replay --rules rules.yaml --output runs/eval/predictions/witness.jsonl
```

   B can write the same `Prediction` format for actual SIE configurations.
   `failure_id` joins an episode once. `method` and `config_id` identify one
   frozen method/settings combination. `action` must reflect the actual routing
   recommendation (`quarantine`, `escalate`, `release`), before human approval.
   A's `quarantine_pr` maps to `quarantine`; its other actions map to escalation.
   `evidence` uses rerun IDs, or history observation IDs for exact matching.
5. In the **separate scoring environment**, freeze the already prepared manifest
   and prediction file, then score. Freeze them before looking at method errors:

```powershell
uv run python -m eval freeze ../witness-private/answers.jsonl runs/eval/predictions/witness.jsonl --output runs/eval/frozen/witness.json
uv run python -m eval score --answers ../witness-private/answers.jsonl --predictions runs/eval/predictions/witness.jsonl --snapshot runs/eval/frozen/witness.json --split test --output runs/eval/scores/witness.json
```

   A snapshot stores basenames and SHA-256 digests, not private paths or labels.
   Keep a separate snapshot for each method. Missing/extra predictions fail by
   default. `--allow-incomplete` emits reconciliation diagnostics **without
   metrics**, so missing cases cannot improve a method's apparent safety.
   Duplicate IDs or mixed settings fail. Manifest leakage is checked across
   both splits before selecting test cases.
6. Compare methods on exactly the same manifest hash and split:

```powershell
uv run --with-requirements eval/requirements.txt python -m eval report runs/eval/scores/witness.json runs/eval/scores/retry.json --output runs/eval/report/final-v1
```

   Outputs contain aggregates only: `comparison.csv`, mandatory `by-origin.csv`,
   limitations, the risk plot, and numbered confusion matrices. No private
   labels or logs are copied. Without matplotlib, CSV still works and an
   explicit `charts-unavailable.txt` explains the missing PNGs.

## Exactly what the numbers mean

FQR is quarantined **verified regressions with independently verified prior
flakiness for the same parameter case**, divided by all such regressions.
Unknown results remain in this denominator. Generic regressions without prior
flake evidence have a separate `all_regression_quarantine` rate. An infra route
that releases a regression is counted separately as `unsafe_release`.
Contradictory unsafe outputs (for example, `unknown` with a quarantine action)
are retained and scored by the actual action, not rejected or silently repaired.

Unknown and escalation rates describe all expected/evaluated episodes, including
pending/unresolved cases for workload analysis. Cause precision/recall and the
confusion matrix use verified causes only. Output includes review-status,
unresolved and group counts. Empty denominators are `null`/blank (N/A), never 0%.
Wilson 95% intervals are included for independent eligible episodes. When
variants share groups, intervals are omitted rather than assuming independence.
Group IDs must cover all correlated variants; statistics cannot infer missing
relationships for you. Natural and constructed strata are always separate.

Cost fields are nullable: unmeasured does not mean free. Report actual model
calls, cache hits, reruns, worker compute seconds, wall seconds and rupee spend.
Use `fresh`, `replay`, or `policy_only`. Worker compute is measured worker time,
not automatically wall time multiplied by configured workers. Per-100 cost is
N/A unless every case has the measurement. Replay reports evidence consumed,
not a new CI or model bill. Cash cost uses measured spend; no guessed conversion.

## Baseline policies (v1)

| Policy | Quarantine recommendation | Otherwise |
| --- | --- | --- |
| Blanket quarantine | Every historically flaky test | Unknown / escalate |
| Always escalate | Never | Unknown / escalate |
| Retry | First target pass among at most 3 saved repeat executions on the failing commit | Unknown / escalate |
| Normalized exact match | Same full test ID and matching signature from earlier verified flake history | Unknown / escalate |
| Witness replay | A's pure verdict, using supplied evidence and hashed rules | Preserve A's verdict/action |

Retry errors, skips and timeouts use its budget but are not passes. Last-good
commit runs never count as retry successes. Exact matching normalizes whitespace
and memory addresses, **preserving assertion values**. Neither reference policy
can edit a repository. Replay does not simulate a full SIE-enabled agent or
pretend a cached run would have been chosen by a different planner.

## Retrieval experiment

`PairAnswer` and `PairPrediction` support independently reviewed same/different
failure-cause pairs from the exact same test/parameter case. Use
`python -m eval pairs --help`. Freeze the threshold using development cases and
score test pairs separately. Cross-split pairs, absent episodes, identity
mismatches and incomplete/duplicate predictions fail. Unresolved pairs and
unreviewed episodes are excluded. Output includes episode/cause counts; pairs
sharing episodes are not independent samples. `ranked_hits` scores top-k only
where an eligible historical match exists; construct eligible sets with the
pre-triage cutoff, never with later fixes.

## Real reproduction and its limitation

See `cases/C001/README.md`, `candidates.csv`, `tripwire.csv`, and
`report/pilot-status.json`. The catalogue selection deliberately uses one small
repository; it is not a random sample of IDoFT or a 15-label gold set. Only C001
has the documented repeated-process trigger. Other repeated runs are hypothesis
probes; passing them cannot refute catalogue flakiness. All 15 attempts and
unresolved/collection-blocked outcomes are preserved.

`python -m eval.pilot --help` captures one bounded Freezegun control/trigger pair.
`python -m eval.pilot_batch --help` runs the selected 15-entry pilot.
Raw XML/stdout and capture records must be outside both checkouts. C001 capture
needs independent human review; there are currently zero verified labels and
zero eligible regressions. Do not display the toy chart as the project result.

The actual integration probe runs A's `run_single_test` three times with the
repeat setting, then calls A's verdict. It is explicitly a three-run adapter
probe, not the full budgeted workflow. All three fresh-worktree reruns passed;
A correctly returned `unknown` / escalation because the original symptom did
not recur. A same-process repetition adapter is needed to reproduce this
particular non-idempotent test automatically. This finding is a useful handoff
to A, not a reason to weaken evidence requirements.

## December 6 integration and review

Start with [current results](results/STATUS.md). Native B predictions, replay
checks, a fresh rerun-all baseline, capped live SIE receipts and two explicitly
constructed matched-control regressions are now published. They do not create
a verified natural held-out benchmark. Separate [A](../docs/person-c/TO_PERSON_A.md)
and [B](../docs/person-c/TO_PERSON_B.md) handoffs identify reproduced changes needed.

New entry points: `python -m eval.collect --help`,
`python -m eval.rerun_all --help`, `python -m eval.controlled_cases --help`,
`python -m eval.controlled_integration --help`, and
`python -m eval.verify_c001 --help`. The external SIE entry script runs with
B's interpreter: `python /path/to/person-c/eval/person_b_entry.py --help`.
Install SDK 0.11.6 there. Keep key files, cache, the spending ledger, raw evidence
and answers outside both checkouts. The trial gate is single-process/sequential,
not a distributed credit controller. Quotes reserve the exact encoded request;
unknown charges remain reserved and cache-only replay forbids new inference.

### Explicit B methods and backends

C's external adapter now uses B's explicit method/backend contract:

| Method | Backend | Adapter behavior |
| --- | --- | --- |
| `no_model_triage` | `none` | No SDK/key/cache/ledger setup; no history supplied |
| `sie_assisted` | `sie` | Existing capped, cached SIE backend; explicit key/ledger/cache required |
| `sie_assisted` | `recorded` | B's offline `RecordedBackend`; no SDK or credentials |
| `rerun_all` | `none` | No SDK or history; replay order fixed to `rules.axis_order` |

For example, using B's interpreter and an updated, clean B checkout:

```text
python /path/to/person-c/eval/person_b_entry.py --source /path/to/person-b triage --episode /private/episode.jsonl --runs /private/new-runs --config-id no-model-v2 --method no_model_triage --backend none --replay /private/saved-run
```

For a fresh investigation, replace `--replay` with `--repo-dir` and `--python`.
For live SIE, use `--method sie_assisted --backend sie` and supply `--key-file`,
`--ledger`, and `--cache`; the existing 20-credit/5-request defaults and
`--cache-only` protection are unchanged. Recorded responses are offline demo
evidence, not a fresh live-model accuracy measurement. Saved test execution
replay (`--replay`) and recorded model responses (`--backend recorded`) are
different choices.

Every Python `triage()` call passes `method=` explicitly. Invalid pairs and
missing methods fail before credentials or the SDK are used. B owns the method
execution semantics: `rerun_all` must skip the infrastructure shortcut, models
and retrieval, execute in rules order, and preserve A's budget. C does not
reimplement that workflow or relabel old predictions. The constructed-control
CLI invocation also explicitly passes `--backend none`.

At this update, published `person-b` was `626af4e`; its CLI still lacked the
announced backend/method update. The adapter deliberately refuses that older
interface instead of scoring old behavior under new method names. Offline
adapter contract tests cover fresh/replay dispatch, pairs, rules order, budget
hooks, provenance and cleanup; a real updated-B end-to-end run remains pending
until B pushes the announced implementation. Historical results stay unchanged.

## Remaining team inputs

The [independent completion guide](../docs/person-c/INDEPENDENT_COMPLETION.md)
adds an offline publication audit, private evidence-only review drafts, repaired
parameter collection, current readiness inventory and PDF export. Run
`python -m eval.publication --manifest eval/release/artifacts-v2.json` without
credentials; use separate private frozen answers to reproduce score metrics.

The [A follow-up](../docs/person-c/A_FOLLOWUP_RESULTS.md) records verified fixes,
the exact chat endpoint under the unchanged strict credit cap, a separate native
A collector, and two portable five-commit attribution cases. Version 1's artifact
manifest belongs to historical checkout `3ae4148`; version 2 audits current data.

- Independent review of C001 and additional natural/constructed episodes.
- Matched buggy/fixed product comparisons and prior flake evidence for eligible
  regressions. A flaky-test cleanup fix alone is not a product regression.
- About 30 reviewed labels / 15 eligible regressions where feasible; report the
  achieved counts and the one-repository selection bias.
- B's real triage predictions, eligible history, model/configuration versions
  and measured costs on a frozen split.
- A's full investigation evidence and production routing outputs.

The evaluation code is usable now; those inputs are required for an honest
held-out comparison and final numbers/video. No teammate was messaged and no
branch was merged by these scripts.
