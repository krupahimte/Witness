# Five-commit attribution development experiment

M101/M102 each contain five commits after the actual last green, including a known product intervention and a harmless same-function edit. Tests are unchanged. Direct pytest controls run outside Witness prove the intervention/restoration contrast. They are constructed, correlated development cases with automated cause checks; independent human adjudication remains pending. There are zero natural attribution cases.

A's attribution component at `f20bd3d` used real coverage and one extra test execution per case, with no model/reranker. It found two positive candidates in each five-commit window. Hit@1 is 1/2 and hit@3 is 2/2. Newest-first and oldest-first each score 0/2 and 1/2 respectively. In M101 the newer harmless same-function comment edit wins a score tie and the culprit ranks second. Hit@3 is easy once only two candidates remain. These results are not a general accuracy estimate.

Native reports, actual control summaries, targeted restoration patches and ranking metrics are preserved here. The sentinel unknown/escalate in component-only Prediction rows means no agent verdict investigation was run; no classification, quarantine-safety or workload rates are reported from it. Baseline ranking policies have no fresh execution bill. Dataset acquisition/control/replay work is separate from the one coverage execution used by each inference.

Portable inputs and Git bundles are in `../../inputs/attribution-v2/`. Both bundles were imported into separate repositories containing only the upstream base; each reconstructed the exact five-commit red history. Private Answer rows contain full culprit SHAs and are frozen outside Git. Predictions were completed in a separate process before the grader opened those answers. Public control summaries are development evidence and must not be supplied as blind inputs.

See `docs/person-c/A_FOLLOWUP_RESULTS.md` for exact replay commands, budget limits and scope. No SIE credits were consumed by this experiment.
