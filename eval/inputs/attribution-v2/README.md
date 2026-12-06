# Portable attribution inputs

Each case folder contains a redacted current FailureRecord, a five-commit window manifest and a small Git bundle. `last_green_commit` is always set. No Answer rows or explicit culprit labels are included here. The histories are intentionally constructed public development examples, not unseen held-out data.

Fetch the bundle's HEAD into a disposable Freezegun checkout that already contains the base `b46da782a7a051081fd51577749cfc0074db0cc6`. The prerequisite is checked by `git bundle verify`. The bundle replay receipts under `eval/results/attribution-v1/` confirm successful import and exact red SHA reconstruction.

Use only `record.json` plus the Git checkout for attribution inference. Keep later causal-control outcomes and the private culprit answers out of the inference process. Both cases share one fault family and have a harmless same-function distractor; do not split these related examples between development and test.
