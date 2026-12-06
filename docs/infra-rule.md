# Infra rule (`witness/infra.py`, `RULE_VERSION = "infra-v1"`)

`infra_evidence(record, concurrent=(), *, window=WINDOW, min_unrelated=MIN_UNRELATED) -> InfraEvidence`

Only this rule may set `FailureRecord.infra_signal`. The verdict engine checks the flag
first and answers `infra` / `escalate` with **zero reruns**, so an infra answer hides any
product regression behind it. A false positive is the costly error; a false negative only
costs a rerun budget. Every choice below leans towards "no".

## The rule

1. Collect searchable text from the record:
   - `log_redacted`, **minus** pytest source-excerpt lines (start with whitespace or `>`)
     and any line containing `assert` (case-insensitive), so a test's own source or
     assertion about a message cannot trigger the rule;
   - `"<error_type>: <error_signature>"`, unless it contains `assert` (an
     `AssertionError` message is the test's claim, not runner output).
2. Match `STRONG_PATTERNS` and `WEAK_PATTERNS` (anchored, specific regexes; ids are
   `<kind>.<class>.<variant>`). No match → `signal=False`.
3. **Mock veto.** If `log_redacted` (all lines, source included) contains a mock marker
   (`Mock`, `MagicMock`, `unittest.mock`, `mock.patch`, `side_effect`, `mocker`,
   `monkeypatch`, `requests_mock`, `responses.add`, `httpretty`, `respx`, `aioresponses`,
   `pytest_httpserver`, `vcr`, `pytest.raises`; case-sensitive, so the `[MOCK]` fixture tag
   is not one) → `signal=False`, for strong and weak matches alike.
4. Any **strong** match → `signal=True`, no corroboration needed.
5. **Weak** match → `signal=True` only if, for one matched class, at least
   `MIN_UNRELATED` distinct other tests have a `Concurrent` failure that
   - is in the same `repo`,
   - is a different test (`test_id` with any `[param]` suffix removed differs from the
     record's; so the same test's retries and other parametrizations do not count),
   - has a different `failure_id`,
   - has a timezone-aware `failed_at` with `|failed_at - record.failed_at| <= WINDOW`
     (naive timestamps are skipped and reported, never guessed),
   - has an `error_signature` matching a pattern of the **same class** and not containing
     `assert`.

## Constants (change any → bump `RULE_VERSION`)

| Name | Value | Meaning |
|---|---|---|
| `WINDOW` | 15 min, both sides, inclusive | same CI run / burst |
| `MIN_UNRELATED` | 3 | distinct other tests needed for a weak class |
| `STRONG_PATTERNS` | classes `runner_lost`, `disk_full`, `oom_kill`, `image_pull` | runner/platform text |
| `WEAK_PATTERNS` | classes `dns`, `registry_connect`, `registry_http_5xx`, `registry_tls` | infra-class text |
| `MOCK_MARKERS` | see step 3 | veto |

Registry hosts: pypi.org, files.pythonhosted.org, test.pypi.org, registry.npmjs.org,
registry-1/index.docker.io, ghcr.io, quay.io, conda/anaconda, objects.githubusercontent.com,
codeload.github.com. `registry_connect.external_refused` also accepts any non-local
`HTTP(S)ConnectionPool(host=...)` with `[Errno 111]`/`[Errno 104]`; localhost, 127.x,
0.0.0.0 and ::1 never match (a refused local port is a test/app bug).

Deliberately **not** patterns: bare `timeout`, `error`, `connection`, `Connection
refused`, `TimeoutError`, `Read timed out`, pytest-timeout's `Timeout >Ns`, exit code 137,
GitHub's `The operation was canceled.` (user cancel or job timeout, which a hanging test
also causes), and OOM-kills of the pytest process (a product memory leak causes those).

## InfraEvidence

`signal`, `rule_version`, `reasons` (human-readable, including near-misses such as
"dns signature but only 2 unrelated test(s) ... (need 3)"), `matched_patterns` (all
matched ids, also when the answer is no), `corroborating_ids` (sorted `failure_id`s of the
concurrent failures that met every condition for the winning class; empty otherwise).

## Examples (all in `tests/test_infra.py`; MOCK fixtures in `fixtures/infra/`)

| Input | Result |
|---|---|
| Real freezegun C001 episode (AssertionError) | no match, no signal |
| `TimeoutError: upload took too long`, + 5 concurrent timeouts | no match, no signal |
| DNS failure to files.pythonhosted.org alone | `weak.dns.*` matched, no signal |
| same + 3 unrelated tests' DNS failures at -10, +1, +15 min | signal, 3 ids |
| same + only 2 unrelated | no signal |
| same + 3 failures of the same test / its parametrizations / itself | no signal |
| same + failures at ±16 min or in another repo | no signal |
| same + 3 concurrent `ConnectionRefusedError` (other class) | no signal |
| `##[error]The hosted runner: ... lost communication with the server` | signal (strong) |
| `OSError: [Errno 28] No space left on device` | signal (strong) |
| test uses `mocker.patch(..., side_effect=ConnectionError("... Name or service not known"))`, + 5 corroborating | **no signal** (mock veto) |
| localhost:8000 `[Errno 111] Connection refused` | no match |
| `fixtures/mock_person_b` `MOCK-infra` ("ConnectionError: registry unreachable") | **no signal** under infra-v1, although that fixture hand-sets `infra_signal: true` |

Integration: a record whose `infra_signal` comes from this evidence goes through
`witness.verdict.verdict(record, [], rules)` to `infra` / `escalate` with no evidence and
zero counts.

## What the orchestrator must supply

`concurrent`: a `Concurrent(failure_id, repo, test_id, failed_at, error_signature)` per
other failure ingested from **the same CI run or the same time window** of the same repo
(other tests' failed observations from the same `gh run view --log-failed` / JUnit report,
or the rest of the ingestion batch). `concurrent_from_record(other_record)` builds one
from another `FailureRecord`. Passing everything from the batch is fine: the rule filters
by repo, test, id and time itself, and ignores the record if it is included. With an empty
list, only strong signatures can ever fire.

### From a file: `--concurrent FILE` (`witness/concurrent_io.py`)

The CLI reads `concurrent` from a JSON lines file with `load_concurrent(path)`. One object
per line, with exactly these keys, each a non-empty string:

```json
{"failure_id": "run123-test_b", "repo": "owner/name", "test_id": "tests/t.py::test_b",
 "failed_at": "2026-12-01T10:00:00+00:00", "error_signature": "ConnectionError: ..."}
```

(shown on two lines here; in the file each object is on one line)

- `failed_at`: ISO 8601 **with a time zone** (`+00:00` or `Z`).
- `error_signature`: the first line of the failure, as in `FailureRecord.error_signature`
  (already redacted).
- Lines that are only whitespace are skipped.
- Strict: bad JSON, a missing or unknown key, a wrong type, an empty value, no time zone or
  a repeated `failure_id` stops the run with `<file> line <n>: <problem>` before any file
  is written. Nothing is silently dropped.
- `triage.json` records `input.concurrent_file` and `input.concurrent_count`.

## Known risks

False negatives (accepted, cost = reruns):
- Weak infra failures in a run where fewer than 3 other tests hit the network.
- Corroboration uses only `Concurrent.error_signature` (first line). If the infra detail is
  only in a chained cause further down, the neighbour does not count.
- The mock veto fires on any mention of a marker, including unrelated mocks in the same
  log, and on `pytest.raises`.
- Strong runner signatures (runner lost, image pull) are job-level log lines; if ingestion
  keeps only per-test pytest output (`log_redacted` is the last 4000 characters of the
  test's traceback), they never reach the record. **Not verified** against a real
  ingested job log.
- Pattern texts were written from known pip / urllib3 / Docker / GitHub Actions message
  formats; they are tested only against MOCK strings, **not** against real CI logs.
- Host names are matched after local redaction; redaction keeps host names today, but a
  later model-based redaction pass that masks hosts would silence registry patterns.

False positives (the costly ones):
- `[Errno 28] No space left on device` is treated as strong; a product that fills a disk
  (e.g. a log-rotation regression writing to the runner's tmp) would be called infra.
- A product that calls an external service and has a bug causing DNS failures for a
  hostname it builds (e.g. a malformed URL host) could, if 3+ tests share that code path
  in the same run, be corroborated. Tests of one shared broken client are "unrelated" by
  test_id but not by cause. Mitigation not implemented: requiring the failures to span
  different files or different stack frames.
- A test that raises infra-like exceptions from a hand-written fake (no marker from the
  list) is not vetoed.
- A record of a test that failed for its own reason while the run also had a DNS outage is
  only at risk if its own text contains an infra signature; the rule never borrows the
  neighbours' text.
