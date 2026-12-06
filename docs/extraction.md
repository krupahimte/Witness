# From a failed observation to A's FailureRecord

`witness.extraction` promotes one `FAIL` observation from `witness.ingestion`
into A's `FailureRecord`. It uses code only and makes no model calls. Every
observation becomes either an **episode** or a **blocked** row.

- **Episode:** the validated `FailureRecord`, plus metadata the strict schema
  cannot hold: execution ID, provenance, how identity and time were resolved,
  redaction counts, omitted frames and tool versions. Only `record` goes to A.
- **Blocked:** the execution ID, the reported identity and every reason it
  could not be promoted. Nothing is guessed to fill a gap.

```text
python -m witness.extraction runs/ingestion/normalized/junit.jsonl --output OUT \
    [--identity-map map.json] [--repo-root PATH_OF_LOCAL_CHECKOUT]
```

## Rules

| Field | Source | Blocked when |
|---|---|---|
| `test_id` | A pytest node ID as reported, or a reviewed `--identity-map` entry for a JUnit identity | JUnit identity with no mapping |
| `commit` | Ingestion `--commit` or the source | Missing or not a full 40-character SHA |
| `failed_at` | The observation timestamp, else the enclosing JUnit testsuite start (aware only) | No time, or a time without a zone |
| `error_type`, `error_signature` | pytest's final `path:line: Type` line, the first `E` line, the message, or a native `Type: message` line. Values are never normalized | Neither type nor message |
| `stack_frames` | Final exception only, outermost first, repository files only, `/` paths, symbol from the frame's `def` line or `in name` | Never blocks. A repository frame without a verifiable symbol is omitted and counted |
| `log_redacted` | The redacted traceback, last 4000 characters | — |
| `infra_signal` | `false` until the corroborated infrastructure rule exists | — |
| `last_green_commit` | `null` until there is prior passing evidence for the same target | — |
| Model fields | `null` until backed by inference | — |

A JUnit `error` element is ingested as `UNKNOWN` and is never promoted. It is
never dropped either: the CLI writes it to `blocked.jsonl` (and its count)
with `outcome is UNKNOWN, not FAIL` and a phase reason. pytest's
`failed on setup with ...` message gives `setup_error`, `failed on teardown
with ...` gives `teardown_error`, `collection failure` gives `collection_error`,
`internal error` gives `internal_error`, and any other message (other
producers) gives `error_phase_unknown`. A testcase with an unrecognized result
marker (also `UNKNOWN`) is blocked the same way with `unrecognized_status`.
Passes and skips are still not written. A suite start time precedes the failure, so using it as
`failed_at` keeps prior-only history conservative. `failure_id` is
`wx-` plus a hash of the execution ID, so reimporting gives the same episode.

`witness.redaction` runs locally before any text is stored in the record. It
removes tokens, key-value secrets, URL credentials, authorization headers,
private keys, e-mail addresses, home directories and other absolute Windows
paths. The checkout given by `--repo-root` becomes `<repo>/`. Numbers and
assertion operands are kept. Model-based PII redaction is a later stage.

## Known duplicate risk

The same report bytes imported from two different paths give two separate
observations, and so two episodes, because the artifact URI is part of the
execution ID (FINDING-4, kept as a strict xfail; behaviour unchanged for now,
and `test_cli_keeps_multiple_reports_with_identical_bytes` still expects
separate observations). Consumers can detect such
copies with `provenance.artifact_sha256` plus
`source_metadata.testsuite_timestamp`: the same digest and the same timestamp
mean the same run. The suite `hostname` and the CI job are not captured, so
they cannot be used to tell copies apart.

## Reference case: fresh Freezegun capture (C001 target)

Captured 2026-12-04 21:35 UTC on Windows 11, Python 3.11, C's pinned
`eval/cases/C001/requirements.txt`, commit
`b46da782a7a051081fd51577749cfc0074db0cc6`, using C's session trigger
(`pytest-repeat --repeat-scope=session --count=2`). Control: one pass. Trigger:
`[1-2]` pass, then `[2-2]` failure at `tests/test_class_import.py:135`. The raw
XML stays private. `fixtures/person_b/` holds the redacted XML (hostname
removed), the reviewed identity mapping, the extracted episode, and the failure
signature captured by A's probe for the same trigger.

```text
python -m witness.ingestion junit trigger.xml --repository spulec/freezegun \
    --commit b46da782a7a051081fd51577749cfc0074db0cc6 --run-id C001-fresh-b-trigger \
    --attempt 1 --artifact-uri witness-private://C001-fresh-b/trigger.xml --directory OUT/ingestion
python -m witness.extraction OUT/ingestion/normalized/junit.jsonl --output OUT/extraction \
    --identity-map fixtures/person_b/freezegun-C001-identity-map.json --repo-root PATH_OF_CLONE
```

Checked against A's code at `51132d2`:

| Check | Result |
|---|---|
| `FailureRecord` validation | Passes |
| `signature.compare(record, probe signature of the same failure)` | `match`; `message_match` with frames removed |
| Same comparison for C001's committed record | `different`: its message is the source line, not the raised message |
| Two different assertion values at identical frames | `match`: frames decide and the message is ignored |
| `record_investigation` with the real runner, default rules | 6 repeat and 2 isolation passes, environment, shuffle and xdist blocked, verdict `unknown` / `escalate`, "the original failure was not reproduced" |
| C's `Observation` and `Prediction` | Both validate |

Shuffle and xdist were blocked because C's pinned environment has neither
pytest-randomly nor pytest-xdist. The time zone axis is unsupported on Windows.
These are unsupported triggers, not failed reproductions. Fresh processes remove
the retained module state this failure needs, so `unknown` is the correct answer
until A adds an explicit same-process experiment.
