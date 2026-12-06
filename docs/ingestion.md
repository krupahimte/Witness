# Historical test execution ingestion

Use `TestExecutionRecord` for a single observed execution. A failed execution may
reference the existing failure episode through `failure_id`. Both adapters leave
that link unset. Pass and fail observations for the same test are evidence for
investigation. A flakiness diagnosis requires additional evidence.

## Run the collectors

```text
python -m witness.ingestion junit first.xml second.xml --repository owner/repo
python -m witness.ingestion test-flare dev.json --repository home-assistant/core
python -m witness.idoft runs/catalogue
```

The ingestion CLI copies input bytes to `runs/ingestion/raw/<sha256>` and writes a
JSONL snapshot under `runs/ingestion/normalized/`, one file per format. Use
`--directory` to choose another destination. Each successful command replaces
that format's snapshot with the observations from all inputs supplied in the
command. Use distinct directories to keep separate snapshots. A malformed or
conflicting observation aborts the import before any output is written.

`--artifact-uri` preserves an upstream URI for a single input. For XML extracted
from an archive, use the archive URI and `--artifact-member` with the exact
member path. In that case the checksum covers the member bytes being imported.
For a batch of local reports the default provenance uses each resolved file URI.
Keep those paths stable across repeated imports. Inputs and normalized records
may contain original log text. Review and redact before sharing or using it for
inference.

## Pytest JUnit XML

- Reads individual XML reports with a `testsuite` or `testsuites` root. Every
  testcase is an observation. Pass, failure, and skip map to `PASS`, `FAIL`, and
  `SKIP`. An XML error or an unrecognized result marker maps to `UNKNOWN`.
  Original testcase attributes, XML status, and status attributes are retained.
- Reads elapsed seconds from testcase `time` and captures failure or error
  messages and bodies. Actual run context can be supplied with `--commit`,
  `--run-id`, and `--attempt`. Those options apply to every report in the
  invocation. Use the adapter API for different context per report.
- Uses an explicit XML `nodeid` where present. Otherwise the identity is a
  serialized tuple of the reported file, classname, and name. Match the same
  repository and identity kind across reports. Joining a JUnit identity to a
  pytest node ID requires an explicit mapping. Report position identifies the
  source row. Timestamp, environment, and execution order are unknown.

## Test-flare

Pass a published workflow JSON file and its repository. Each entry in
`failed_tests` yields one `FAIL` observation. The run ID and test ID are
available. The source metadata preserves the reported workflow attempt,
workflow creation time, PR SHAs, and per-test evidence, including any
`github_log` excerpt and aggregate `passes` and `failures` counts. Those counts
describe reproduction work. Individual outcomes require individual reports.
Per-test timestamp, duration, and execution order are unknown.

For exports verified against the upstream miner version that parses attempt 1
logs, pass `--verified-attempt-one-logs`. This records execution attempt 1 and
uses `pull_request.merge_sha` as the reported workflow head SHA when supplied.
Use the default import when the miner version is unknown. The workflow-reported
`run_attempt` remains available in either mode.

[Test-flare JSON sample](https://raw.githubusercontent.com/test-flare/flaky-test-dataset/main/data/home-assistant/core/dev.json) ·
[Upstream miner](https://raw.githubusercontent.com/test-flare/flaky-test-dataset/main/src/workflow_miner.py)

## Identity and extending ingestion

Normalize GitHub repository slugs to lowercase. Preserve test spelling,
including parameter IDs. Reimporting the same observation in a batch yields one
record. A reused execution ID with different data or provenance raises a
conflict. JUnit identity includes the artifact URI, member, checksum, optional
run context, and testcase index. Distinct reports with identical bytes have
distinct observation IDs when their source coordinates differ. Test-flare uses
repository, workflow run ID, pytest node ID, and verified execution attempt.
Test-flare's published map can only represent one entry per test in a workflow
row. Job or matrix identity may be unavailable.

To add an execution adapter, implement a reader that accepts artifact bytes and
source context and returns validated `TestExecutionRecord` values. Define the
native observation key and record locator and document how raw source outcomes
map to normalized values. Use `null` for missing fields and preserve source
labels as evidence. The IDoFT catalogue collects test metadata. Gruber,
Freezegun, and Flask-Smorest evidence adapters are follow-on work.
