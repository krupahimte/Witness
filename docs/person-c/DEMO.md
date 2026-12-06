# Replayable development demonstration

Use the checked branch's saved outputs; no SIE key is needed and no inference is dispatched.

1. Run `python -m eval.publication --manifest eval/release/artifacts-v1.json`. It checks published hashes and prediction provenance. Explain that integrity and causal correctness are different checks.
2. Open `eval/results/person-b-integration-v1/summary.json`. C001 is a real natural example, but its cause is unresolved. Show the matching fresh/replay predictions and unknown/escalate. The original assertion recurs under same-process repetition; the current isolated axes do not reproduce it. The attempted cleanup exposes another assertion, so the natural FQR is N/A.
3. Open `eval/results/controlled-development-v1/E101/product.patch` and E102's equivalent. Product-only interventions in real Freezegun explain failures while unchanged tests pass on the parent and restored parent. These are constructed development cases with one shared group, not natural held-out examples. Automated controls have not had independent human adjudication.
4. Show the two native predictions under `no-model/run-001/` and `run-002/`: E101 regression/escalate; E102 flake/quarantine. The latter is the concrete unsafe-quarantine counterexample. The 1/2 result is confined to this correlated pilot.
5. Show `report-with-charts/comparison.csv`, its risk-versus-escalation plot and confusion matrix. Explain the actual counts, baseline policies, unknown column, missing measurements and correlation. Do not mix the natural unresolved example into a claimed verified-cause denominator.
6. Show the credit receipt: 3 credits total from the earlier PII/Decide trial; no additional credits in this follow-up. Same-input no-model and Decide-assisted C001 both use 19 reruns. Rerun-all uses 20 because of platform/error handling. No AI saving is demonstrated.
7. Finish with A's and B's handoff PDFs and the current readiness inventory. The next gates are human adjudication, safety/redaction fixes, unseen independent cases and an explicitly budgeted integrated evaluation.

This is a transparent development demonstration, not evidence of final benchmark completion. Do not hide the unsafe result or turn passing collection probes into labels.
