# B provenance and blocked-error handoff

Checked published B head: `1dc59e61cf7a1beb32a4c67a8945514d5a702344`. Existing execution IDs, failure IDs, predictions, answer keys and scored results remain unchanged. No SIE calls, branch merges, or changes to B source are involved.

## Copied reports without ID changes

Use B's pair `provenance.artifact_sha256` + the ORIGINAL `source_metadata.testsuite_timestamp` to identify the JUnit report/run. Do not substitute an inferred failure time or a file's path/mtime. One report can contain multiple tests and repeated executions; retain their distinct `provenance.record_locator` values. C deduplicates equal report-pair + locator, keeping the first original observation and its ID/bytes, and records duplicate-ID aliases separately.

Different locators remain separate, even if they share the same report key. Different suite timestamps remain separate. Missing key fields are flagged and preserved, not guessed. Equal keys with conflicting execution metadata are refused rather than silently resolved. This is intake/cohort preparation before inference and freezing, never an unrecorded deletion from already scored predictions.

```text
python -m eval.junit_cohort --observations /private/original-observations.jsonl --output /new/private/deduped
python -m eval.collect /private/run-one /private/run-two --source-commit <full-B-SHA> --observations /private/original-observations.jsonl --output /new/collection
```

The first command prepares the canonical observation file and alias audit. The second optionally validates selected native predictions against the original provenance, rejecting two differently named IDs for the same original execution before writing a collection. It does not regenerate IDs or quietly repair an already frozen cohort. Run each method/config/mode as its own cohort; a replay is not a new source episode.

Episode envelopes and B's existing triage metadata do not retain `source_metadata`, so the original observation JSONL is required for this extra validation. C does not invent missing source timestamps for older saved outputs. Existing frozen evaluation publications remain auditable as before.

## Finding 3: published CLI versus announced fix

At the checked published commit, `witness.extraction.main` still skips every non-FAIL observation. A targeted synthetic check with setup, teardown and testcase-level collection errors produced **zero native blocked rows**. The announced CLI fix therefore is not yet verified in this published head. This is a version mismatch, not a claim that B's local fix does not exist.

C's new external `eval/person_b_extract_entry.py` uses B's extraction API for FAIL and UNKNOWN/error records, so errors receive B's actual explicit Blocked reasons instead of disappearing. PASS/SKIP observations remain accounted for as history. Reconciliation requires episodes + blocked + history to equal retained observations. The adapter never turns an error into a passing or verified-cause episode.

Run with B's interpreter/source, keeping raw observations outside both checkouts:

```text
python /path/to/person-c/eval/person_b_extract_entry.py --source /path/to/person-b --observations /private/deduped/observations.jsonl --output /new/private/extracted
```

The fixture imported the same six-row JUnit XML from two paths: 12 input observations became 6 unchanged originals; extraction kept 1 failed episode, 3 blocked errors with reasons, and 2 history observations. It is an adapter software test, not additional benchmark data. See `b-provenance-handoff.json` for counts and the tested B SHA.

Collection errors without individual testcase records cannot be reconstructed from aggregate counts by this adapter. Preserve their source artifact and record the missing execution detail as a collection blocker. Do not invent observations from job totals.

Needed from B: publish the Finding-3 CLI change and identify its commit. C can then recheck the native CLI and retire the workaround when behavior matches. Finding-4's ID change remains deferred as agreed; future intake uses source provenance while existing scored IDs stay stable.
