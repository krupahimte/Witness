# Native pipeline integration: public C001 development episode

`summary.json` is the experiment index. Each collection keeps B's native `run-001/prediction.json` unchanged alongside validated scorer JSONL and provenance. `original-*` use B's original fixture; `no-model`, `sie-fresh` and `sie-replay` use the same [compact source assertion](../../inputs/C001-source-assertion-v1/). Preprocessing removes the expanded sys.modules dictionary, retaining the exact failing source expression. Do not compare differing input representations as a model ablation.

`rerun-all` is a fresh fixed-plan execution, not a policy over saved results. The simple baseline JSONL files are policies over evidence. Replay collections are validation checks, not extra independent episodes or new compute bills. Parallel aggregate worker compute is unmeasured; the collector documents why its scoring row has null even if the original B file contains subprocess elapsed time.

`cleanup-counterfactual.json` records a failed causal verification: the documented cleanup clears the original assertion but another assertion fails. C001's natural cause remains pending. The report's zero confusion counts and N/A FQR do not mean perfect accuracy.

`credit-usage.json` records a 3-credit bounded trial. `live-smoke.json` is a synthetic PII connectivity/cache check, not a benchmark case. Actual cached and live Decide pipeline outputs are preserved separately. Classification/retrieval were not funded after their quotes exceeded the cap.

Recreate from fresh private native artifacts using `python -m eval.integration_report --help`. This builder deliberately refuses existing output/private snapshot files. Raw logs, private labels and keys are not published. For an independent owned CLI run, use B's `python -m witness triage`; for the capped SIE API adapter, see `python eval/person_b_entry.py --help` in B's interpreter. Pin B commit and SDK 0.11.6 first.
