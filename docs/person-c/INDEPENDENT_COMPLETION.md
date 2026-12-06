# Independent Person C completion

Follow-up: A's fixes and five-commit attribution cases are now checked; see
[current results](A_FOLLOWUP_RESULTS.md). These commands use the current v2
publication manifest. The v1 manifest belongs to historical checkout `3ae4148`.

This follow-up uses zero additional SIE calls or credits. The earlier measured trial remains 3 credits. Person A/B source, branches and runtime policies are not edited.

## Delivered without waiting for teammates

- Repaired parametrized same-process probe selection and retried C011/C012 with the exact original target identities. Both now collect and pass all observed probes: 12 target executions across two control/repeat pairs per case. Passing probes do not establish a cause. The latest natural pilot is 15 attempted, 1 reproduced-pending-review, 14 unresolved, 0 collection-blocked, and 0 verified natural causes. Old blocked attempts remain in the historical register.
- Removed the capture tool's assumption that the candidate environment has pip. Installed-package inventory now comes directly from that interpreter's metadata without modifying its environment. Candidate subprocesses do not inherit SIE_API_KEY.
- Prepared a private evidence-only review packet with 3 unresolved episode drafts and 3 unresolved cause-pair drafts. No predictions or model decisions are copied. The entire related family stays in development. The reviewer must inspect raw evidence, record disagreements and provide independent adjudication before label promotion.
- Added a reusable offline publication audit: published byte hashes, native prediction provenance, complete cohorts and score-to-prediction linkage. With private frozen answers supplied separately, it recomputes all published metric dictionaries. It makes no model or CI calls. Hash integrity is not proof of a correct cause label.
- Added a current case inventory/readiness report, reproducible demonstration notes, and two linked two-page PDF handoffs. PDF source is the reviewed A/B handoff text; no credentials or private answer rows are included.

## Run from a fresh person-c checkout

Validation: the follow-up full suite completed with 220 passed and 1 documented
Windows TZ skip. All 12 published score dictionaries were independently
recomputed from the existing private frozen answer files. The PDF exporter was
executed and all four final pages were rendered with Poppler and visually checked.

```text
uv sync --locked
uv run python -m eval.publication --manifest eval/release/artifacts-v2.json
uv run python -m eval.review_packet --output <new-private-directory-outside-checkout>
```

To re-score every published comparison, supply the original frozen PRIVATE answer files (from C's evidence archive):

```text
python -m eval.publication --manifest eval/release/artifacts-v2.json --answers <private-C001-answers.jsonl> --answers <private-constructed-answers.jsonl> --answers <private-attribution-answers.jsonl>
```

There are 12 scored method/cohort reports, 7 original B prediction files, and a separate fresh rerun-all prediction. Replay outputs are not independent episodes. Re-running the integrity audit uses the published bytes; re-running a constructed experiment creates a new dataset and can yield different E102 outcomes.

For PDF regeneration use `python -m eval.export_handoffs` in a runtime with ReportLab. The optional export dependency is not required for scoring. Inspect each exported page before sharing. The checked PDFs are in `output/pdf/`.

## What cannot honestly be completed alone

Independent human review cannot be replaced with self-review. More natural cause-verified episodes require targeted source/trigger evidence; all-pass probes do not supply that. The current public development family cannot become an unseen held-out set. Full SIE and optional LLM-only comparisons need separately declared configurations and a funded budget. Corrected end-to-end outcomes and production actions require A/B's fixes. No final production accuracy, safety rate, cost saving, retrieval accuracy or completed held-out evaluation is claimed.
