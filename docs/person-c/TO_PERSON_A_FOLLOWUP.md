# Person A follow-up: fixes checked and attribution cases ready

Checked `person-a` at `f20bd3dfc69ccb465f8253bc77ff0942fb90f295`, newer than the requested `b2f4aef`. It includes both fixes, the report rename and attribution. No branch was merged and no PR was published by C. Additional SIE spend: **zero**.

## E101/E102: the unsafe quarantine is fixed in this pilot

- E101: regression/escalate, 12 fresh harness runs (8 fail, 4 pass).
- E102: unknown/escalate, 9 fresh runs (2 red failures, 1 red pass, 6 last-green passes). It no longer proposes quarantine. The explanation correctly says the intermittent symptom did not fail on the last good commit and could be a new intermittent bug.

The original frozen causal answers were reused. The older B-based result had 1 unsafe quarantine out of 2; this A recheck has 0 out of 2. These are two correlated constructed development cases, with automated controls and human review still pending. This is a fix verification, not a population safety claim. E102 uses OS randomness, so new attempts need not have identical draws.

The signature fix also passes direct software probes: changed assertion values are different with matching frames and without frames; changing only a memory address still matches. Those probes are not benchmark episodes.

## Chat endpoint and credit cap

C's gate now accepts the exact `/v1/chat/completions` path through the same exact-payload preflight and persistent ledger. Tests cover accepted small quotes, cache-only refusal, lookalike endpoint refusal, and rejection of 184/299-credit holds.

The strict ceiling stays **20 credits including unsettled quotes and measured charges**. The earlier 3-credit trial leaves 17 within that ledger. Your reported 184/299 holds are still refused. A low expected final charge cannot guarantee this strict cap. C did not run the guard, agent LLM or reranker live, raise the ceiling, or adopt a spend limit that can overshoot by one call.

## Attribution: two nontrivial five-commit windows

New M101/M102 each have five commits after the actual last green commit, a product defect, and a harmless edit in the same executed function. Parent and pre-defect runs pass; defect/red runs fail; targeted restoration clears the failure while preserving distractors. The test is unchanged. `FailureRecord.last_green_commit` is filled; the private frozen Answer rows have `origin=constructed` and exact `culprit_commit` values.

A's coverage attribution ran once per case with no models: hit@1 = **1/2**, hit@3 = **2/2**. Newest-first and oldest-first each get hit@1 = 0/2 and hit@3 = 1/2. There are two positive candidates per case and only one related development family. No natural attribution or end-to-end agent accuracy is claimed.

## Windows child-process cleanup

C's independent allowlisted pytest probe confirms the child actually starts and cannot finish after normal exit or timeout. The timeout marker is scheduled after the parent's deadline, then checked after its due time. Both checks pass on Windows. The old normal-exit orphan finding is resolved at this snapshot.

Reproduce with A's interpreter: `python /path/to/person-c/eval/person_a_process_entry.py --source /path/to/person-a --private /new/private/directory`. It creates a disposable bounded test repository and uses your real runner.

## Formats and replay handoff

`agent_report.json` is now the A format. C added a dedicated `eval.collect_person_a` adapter, preserving your native report and validating verdict, routing, run IDs, control identity and suspects. B's collector explicitly refuses A folders. The current A adapter accepts model-free runs only; it does not invent live-model cost measurements. Attribution coverage's extra execution is counted separately from harness runs.

The records and portable Git bundles are under `eval/inputs/attribution-v2/`. They include no Answer rows. The frozen private culprit labels remain outside Git for offline grading after predictions are frozen. Replay commands and label-store guidance are in the [follow-up guide](A_FOLLOWUP_RESULTS.md).

## What needs attention next

M101 ranks the harmless same-function edit above the culprit because both receive the same score and newer wins. Consider ignoring comment-only changes or comparing function syntax before/after; retain a test for this distractor. Do not hardcode these public cases. Hit@3 here is easy once only two positive candidates remain.

Guard, audit log, agent, quarantine PR and attribution are implemented in the checked source. PR publication requires guard checks and a person typing the function name; Witness does not merge. C exercised model-free investigation/attribution and software tests, not a live guard-approved PR publication. A's full suite: **455 passed, 1 Windows TZ skip**.

Next integration step: combine A's checked behavior with B's current pipeline in the team's integration branch, then rerun the shared cases. C changed and pushed only person-c.
