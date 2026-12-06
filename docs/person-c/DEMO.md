# Replayable development demonstration

Use the checked branch's saved outputs; no SIE key is needed and no inference is dispatched.

1. Run `python -m eval.publication --manifest eval/release/artifacts-v2.json`. It checks published hashes and prediction provenance. Explain that integrity and causal correctness are different checks.
2. Open `eval/results/person-b-integration-v1/summary.json`. C001 is a real natural example, but its cause is unresolved. Show the matching fresh/replay predictions and unknown/escalate. The original assertion recurs under same-process repetition; the current isolated axes do not reproduce it. The attempted cleanup exposes another assertion, so the natural FQR is N/A.
3. Open `eval/results/controlled-development-v1/E101/product.patch` and E102's equivalent. Product-only interventions in real Freezegun explain failures while unchanged tests pass on the parent and restored parent. These are constructed development cases with one shared group, not natural held-out examples. Automated controls have not had independent human adjudication.
4. Show the historical native predictions under `no-model/run-001/` and `run-002/`: E101 regression/escalate; E102 flake/quarantine. Then show `person-a-recheck-v1/`: the checked A fix changes E102 to unknown/escalate and unsafe quarantines to 0/2 on these cases. Both results are confined to the correlated development pilot.
5. Show `report-with-charts/comparison.csv`, its risk-versus-escalation plot and confusion matrix. Explain the actual counts, baseline policies, unknown column, missing measurements and correlation. Do not mix the natural unresolved example into a claimed verified-cause denominator.
6. Show the credit receipt: 3 credits total from the earlier PII/Decide trial; no additional credits in this follow-up. Same-input no-model and Decide-assisted C001 both use 19 reruns. Rerun-all uses 20 because of platform/error handling. No AI saving is demonstrated.
7. Show the five-commit attribution controls: hit@1 1/2, hit@3 2/2, one related family and two positive candidates per case. Then show the refreshed handoffs and readiness inventory. The next gates are human adjudication, combined A/B integration, unseen independent cases and an explicitly budgeted model evaluation.

This is a transparent development demonstration, not evidence of final benchmark completion. Do not hide the unsafe result or turn passing collection probes into labels.
