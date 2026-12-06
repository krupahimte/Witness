# Current Person C results

Latest recheck: A at `f20bd3d` returns E101 regression/escalate and E102
unknown/escalate, addressing the earlier unsafe quarantine. Normal-exit and
timeout child cleanup pass independent Windows checks. A's full suite passed
455 tests with one TZ skip. [Five-commit attribution](attribution-v1/) gives
hit@1 1/2 and hit@3 2/2 on two correlated constructed controls, with zero
additional SIE spend. [Current follow-up](../../docs/person-c/A_FOLLOWUP_RESULTS.md)
and [readiness inventory](readiness-v2/) supersede earlier status for these items.
The current offline publication manifest is `eval/release/artifacts-v2.json`.

Follow-up: the independent work is in [completion notes](../../docs/person-c/INDEPENDENT_COMPLETION.md).
[Parameter retries](parameter-retry-v1/) clear the two collection blockers without creating new labels.
[Current inventory](readiness-v1/) records 15 natural candidates (1 reproduced-pending-review,
14 unresolved), 2 constructed controls in one group, and zero independently human-reviewed causes.
Shareable PDFs are in `output/pdf/`. The publication audit works offline with no SIE key.

Read the two experiments separately:

| Experiment | Evidence | Interpretation |
|---|---|---|
| [C001 native integration](person-b-integration-v1/) | 1 natural development episode, 5 validated B outputs, fresh baseline, equivalent replays | 0 verified natural causes; FQR N/A; unknown/escalate |
| [Controlled development pilot](controlled-development-v1/) | 2 constructed product regressions, 1 correlated group, parent/change/restored controls | 1 unsafe quarantine / 2 eligible regressions; automated causal checks, human review pending |

Live SIE: 3 settled credits, 2 inference requests, ceiling 20 credits / 5 requests. PII smoke and Decide connected; other component quotes were blocked. No full SIE accuracy, model benefit, or LLM-only result is claimed. Same-input no-model and SIE both used 19 reruns. Rerun-all used 20; the difference is Windows unsupported-axis handling, not an AI saving.

[Person A changes needed](../../docs/person-c/TO_PERSON_A.md) and [Person B changes needed](../../docs/person-c/TO_PERSON_B.md) separate confirmed bugs, existing working behavior, and planned work. [Review scope](../../docs/person-c/REVIEW_SCOPE.md) records branch snapshots and limitations. Earlier pilot files elsewhere in eval are historical, not additional verified labels.
