# A follow-up results and reproducibility

Tested A snapshot: `f20bd3dfc69ccb465f8253bc77ff0942fb90f295`. Requested snapshot `b2f4aef` is an ancestor. Observed B snapshot: `1dc59e61cf7a1beb32a4c67a8945514d5a702344`; it was not used for the model-free A recheck. The original B ingestion snapshot `fe3132a` prepared records from independently captured XML. Only person-c is changed/pushed.

## Verified changes

Fresh real A agent investigations: E101 regression/escalate (12 harness runs), E102 unknown/escalate (9 runs including six passing last-green controls). The original frozen constructed answers were reused. Unsafe quarantine changes from 1/2 in the earlier B snapshot to 0/2 in this A snapshot, in one correlated development group. E102 is stochastic, so these are the same causal cases, not identical random draws. See `eval/results/person-a-recheck-v1/` for native agent reports, normalized predictions, score, comparison chart and source provenance.

Independent Windows child cleanup: normal exit and timeout both pass; child creation is confirmed and delayed markers never appear. The timeout child marker is scheduled after the deadline and checked after it would have fired. An earlier draft of C's probe scheduled that marker too early; its invalid timeout result is retained privately, excluded from findings, and corrected in the published v2 probe. Source A's full suite passed 455 tests with one documented Windows TZ skip. Direct software probes also confirm numeric assertion differences remain different with/without frames, while memory-address-only changes still match.

Guard/audit/agent/quarantine/attribution code is present. `witness.pr.approve` requires a configured guard, checks the text, asks for the test function name and records human approval before push/PR creation. C did not invoke that publishing path or approve a PR. These software checks do not imply a new live guard/model trial.

## Budget decision

`TrialBudget.attach` now allows the exact `/v1/chat/completions` endpoint. Every allowed request still requires a quote for the final encoded payload before dispatch. Cache-only mode and unknown endpoints remain blocked. Tests simulate small accepted chat quotes and rejected holds of 184 and 299 credits; no inference requests are sent by these tests.

The strict cap remains 20 credits shared across settled charges and unsettled quoted liability, with the existing request ceiling. The previous ledger records 3 settled credits. A's reported 184/299-credit holds do not fit the remaining 17, even if expected final charges are much smaller. There is no honest hard-20-credit guarantee if we reserve less than the worst-case quote without a separate enforceable provider spending bound. Do not silently reset the ledger, raise the cap, or use a soft limit that can overshoot by a call. Additional live SIE spend in this follow-up is zero.

## Multi-commit attribution dataset

M101/M102 are constructed in real Freezegun with unchanged tests and dependencies. Each has five commits after `b46da782a7a051081fd51577749cfc0074db0cc6`, including a product fault and a harmless edit in the same executed function. The defect sits at different positions. Parent/pre-defect runs pass; defect/red runs fail; restoring only the datetime assignment clears the failure while retaining distractors, and restoring the red code brings it back.

The private frozen Answer rows include `origin=constructed`, exact `culprit_commit`, and automated causal verification with human review still pending. Both share one correlated family. Every input FailureRecord retains the actual `last_green_commit`. No answer rows are supplied to A's component process or committed to Git.

Inputs: `eval/inputs/attribution-v2/M101/` and `M102/` each contain `record.json`, `window.json` and a portable `history.bundle`. Results: `eval/results/attribution-v1/` includes native attribution, actual factual control summaries, ranking predictions, metrics and successful bundle import receipts. Bundles contain only the five constructed commits and require the upstream base commit already present.

To replay a window in a disposable Freezegun checkout containing the base:

```text
git fetch /path/to/person-c/eval/inputs/attribution-v2/M101/history.bundle HEAD
git switch --detach FETCH_HEAD
```

Then, from A's checkout/interpreter:

```text
python /path/to/person-c/eval/person_a_attribution_entry.py --source /path/to/person-a --record /path/to/person-c/eval/inputs/attribution-v2/M101/record.json --repo /path/to/disposable-freezegun --python /path/to/freezegun-python --output /new/private/attribution.json
```

The target Python needs the recorded historical dependencies plus coverage 7.18.0. This runs only attribution and one coverage test, with no SIE/reranker. Repeat for M102. Do not treat the `unknown/escalate` sentinel in component Prediction rows as a full agent verdict. Only attribution metrics are published for this experiment.

Results: A coverage attribution hit@1 1/2, hit@3 2/2; newest-first and oldest-first each hit@1 0/2, hit@3 1/2. Each case has two positive candidates despite five commits. M101's harmless same-function comment edit wins a score tie because it is newer; the true culprit ranks second. Ignoring comment-only or syntax-equivalent function changes is a possible improvement for A. No natural attribution accuracy, independent sample interval, live reranker benefit or held-out performance is claimed.

## Collector seam and current audit

A writes `agent_report.json`; B's native format remains separate. `eval.collect_person_a` validates record/control identity, verdict/route, evidence/run IDs, native suspects and costs. It counts attribution's extra coverage execution when present and refuses model-derived planning/explanations whose cost it cannot measure. B's collector explicitly rejects A folders.

Current publication manifest: `eval/release/artifacts-v2.json`. Version 1 belongs to historical checkout `3ae4148`; updated handoffs intentionally do not match its old hashes. The v2 audit validates both native formats and component ranking provenance. With the three private frozen answer keys supplied separately, it reproduces the classifier reports and the three attribution metrics sets. Never place these keys inside either inference checkout.

The current public family has 15 natural candidates (one reproduced-pending-review, 14 unresolved, zero cause-verified natural labels) and four related constructed controls. Human adjudication, unseen independent cases, full combined A/B integration and an explicitly funded model comparison remain separate gates.
