# Review scope and validation, 6 December 2026

Latest A follow-up at `f20bd3dfc69ccb465f8253bc77ff0942fb90f295`: 455 passed /
1 Windows TZ skip; independent child cleanup and signature probes pass. E102 is
now unknown/escalate. C's focused evaluation suite passes 52 checks. Five-commit
attribution controls are reported separately from end-to-end classification.
Observed B head is `1dc59e6` (redaction-v2 published); that newer B snapshot was
not re-tested in this follow-up. See [current handoff](TO_PERSON_A_FOLLOWUP.md).

Follow-up validation: 220 passed / 1 Windows TZ skip in the full suite; 46 final
evaluation checks passed. All 12 published score dictionaries were reproduced
offline from private frozen answers. See [independent completion](INDEPENDENT_COMPLETION.md)
for parameter-collection repairs, review drafts and the artifact audit. Zero
additional SIE calls or credits were used.

Snapshots: A `51132d2239298b08b32ce6e7eeb7f4bf5d597863`; B `fe3132a00ddc6a485d9eef6e10f13619a24ef936`; C started at `1a9e3c32fbbafae20cbb65d32df6b1df6df89512`. Only person-c is changed/pushed. No merges or messages to teammates.

Review covered the available repository code and handoffs for contracts, ingestion, redaction, matching, verdicts, execution/worktrees, evidence/replay, model backend/cache, CLI selection and cost reporting. This is not a claim that every possible defect was excluded. Planned unimplemented features are distinguished from reproduced bugs in each owner's handoff.

Validation executed on Windows: B normal suite 397 passed / 1 skipped / 17 xfailed; forced matching 3 failed / 3 passed; forced extraction/redaction 14 failed / 41 passed. C full-suite snapshot 210 passed / 1 skipped; final evaluation suite 39 passed after later reporting/parser/budget/control-integrity changes. The one skip is the documented Windows TZ limitation. The expected failures are not counted as passes.

Real executions: original C001 fresh/replay; same-input compact C001 no-model/SIE/replay; fresh fixed-plan rerun-all; two product-only fault-injection controls followed by real B triage; independent C001 cleanup counterfactual. No model answer is used as the causal oracle. Runtime processes never receive the private answer key.

Raw logs, XML, frozen answer rows, source worktrees and caches remain outside Git. Public artifacts contain predictions, safe evidence summaries, hashes, model identifiers, credit receipts, charts and constructed patches. The local constructed commit hashes identify disposable experiments; they are not upstream Freezegun commits. Regenerating controls produces new commits/outcomes and is a new experiment, not an exact replay.

Outstanding final-benchmark inputs: independent human adjudication, a broader natural held-out cohort and eligible regressions, cause-pair/retrieval labels, a genuinely executed LLM-only comparison, full budgeted SIE component coverage, and completed production action/attribution scope. They cannot be replaced by toy fixtures, correlated controls, or asserted accuracy. C's tooling and current results are delivered; these data/integration gaps remain explicit.
