# Person B handoff: ingestion, SIE and prediction contract

Historical snapshot notice: this review tested B at `fe3132a`. B has since
published redaction-v2 in `6da7edf` (current observed head `1dc59e6`); that newer
B snapshot was not re-tested in this A follow-up. A's E102, signature and Windows
fixes were independently rechecked at `f20bd3d`; see the [current A follow-up](TO_PERSON_A_FOLLOWUP.md).
Treat the older failures below as historical evidence, not new failures on those newer snapshots.

Reviewed and executed snapshot: `fe3132a00ddc6a485d9eef6e10f13619a24ef936`.
Your branch was not edited or merged. C used a separate checkout and an external adapter.

## Contract confirmation and configuration IDs

Your native `prediction.json` files exist and pass C's validation against the saved triage record and run evidence. C checks identities, run IDs, action mapping, cost mode, configuration, and cohort completeness. Native JSON is preserved byte-for-byte; scorer transport is separate.

- `null` means unmeasured; zero is permitted only for a known zero. Replay `worker_compute_s` stays null. INR stays null when models were called because no INR conversion is available.
- `quarantine_pr` maps to quarantine; `escalate` and `attribute` map to escalate. Nothing currently maps to release.
- Same compact C001 input: `no-model-v1-source-assertion`, `sie-assisted-v1-source-assertion`, and `rerun-all-v1-source-assertion`. Method IDs are `no_model_triage`, `sie_assisted`, `rerun_all`. Constructed controls use `no-model-v1-constructed`. No LLM-only result/config is claimed; reserve a separately versioned ID after choosing and recording an actual model/prompt.

See [validated real outputs](../../eval/results/person-b-integration-v1/) and [collection implementation](../../eval/collect.py). Please preserve explicit method/config IDs when changing prompts, models, rules or preprocessing.

## Fix first: credential redaction and silently dropped errors

Run in your checkout:

```text
python -m pytest tests/test_b_adversarial_extraction.py tests/test_b_adversarial_redaction.py --runxfail -q
```

The review run produced 14 failures and 41 passes. Check the exact test filenames with your tree if renamed. Confirmed cases include unredacted `DB_PASSWORD`, URL `access_token`, `aws_secret_access_key`, Cookie, and quoted dictionary Authorization values. The dictionary Authorization example also survives extracted output. Fix redaction before submitting logs to a model; assert that fake credential values disappear while assertion semantics remain intact. Unlabelled base64 is a documented limitation rather than an arbitrary promise to detect every secret.

JUnit setup/teardown `<error>` entries disappear from blocked counts. Surface them as errors or explicit unsupported/blocked records; don't turn missing ingestion into success. Duplicate report contents under another path create multiple episodes because artifact URI contributes to identity. Deduplicate using stable execution provenance/content while preserving genuinely distinct executions. Lesser issues include chained-exception message selection and parametrized node IDs. These are software fixtures, not natural evaluation cases.

## SIE is implemented as a backend, but CLI does not select it

The CLI currently constructs `NullBackend`, even with a configured key. C's [external entry adapter](../../eval/person_b_entry.py) connected your existing backend through the Python API, without Witness importing `eval/`. Please wire an explicit backend selection into the owned CLI with an opt-in spending cap and provenance. Merely setting a key should not silently spend credits.

C installed SDK 0.11.6 and quoted the exact MessagePack request payload before inference. The trial ceiling was 20 credits / 5 requests; actual settlement is **3 credits across 2 requests**: PII smoke 1, Decide 2. Replay hit cache and spent no additional inference credits. Decide parsed successfully on one compact C001 input and suggested infra, which the deterministic guard correctly rejected for lack of evidence. This verifies connectivity/schema on one input, not accuracy. GLiClass, embedding and reranking quotes exceeded the remaining trial budget and were blocked before dispatch; they remain unverified, not proven broken. No full SIE ablation or LLM-only comparison exists.

Keep funded keys local. Do not copy C's private key, answer key, logs or cache into Git. The public [usage receipt](../../eval/results/person-b-integration-v1/credit-usage.json) contains no key or request text.

## Costs and evidence to improve

`worker_compute_s` currently sums pytest subprocess elapsed times, which is not aggregate worker compute for xdist. C preserves native files but leaves this metric null in scoring for parallel runs. Either rename/document subprocess wall seconds or measure actual aggregate worker usage. Record attempted metered requests and authoritative charges even if application validation fails; returned successful model-call objects alone cannot prove no charge.

Your CLI does not pass concurrent-failure observations for weak infra corroboration. Add a documented input path before claiming those signals work through the CLI. Strong deterministic infra patterns and the model-only-infra safety guard are separate behaviors.

## Shared safety issue: coordinate with A

The inherited engine quarantines E102, an intermittent constructed product regression. See [A's handoff](TO_PERSON_A.md). Signature numeric-value mismatches also reproduce (3 forced adversarial failures). Model routing should not override that safety issue. C001 still returns unknown/escalate, honestly; the cleanup contrast did not establish a verified natural cause.

What works: all normal B tests completed (397 passed, 1 skipped, 17 expected failures), native contract generation, replay equivalence, and a bounded live Decide invocation. The forced failures show why expected failures must remain visible in the final handoff.

Needed from B: redaction/error-ingestion fixes first; explicit live backend selection second; precise cost/provenance and infra inputs next. Then provide predictions on a frozen, independently reviewed natural cohort. C will rescore the outputs without adding `eval/` imports to Witness.
