# RECORDED SIE responses (real, not mock)

Captured by Person B on 5 Dec 2026 from SIE Serverless with `sie_sdk`, before any
Witness SIE code existed. Used to build and test the SIE layer offline, because
the cloud build environment cannot reach `api.superlinked.com`.

| File | What | How |
|---|---|---|
| `models.json` | `SIEClient.list_models()` output, 55 models | `sie_probe.py` |
| `pii-redact-response.json` | `extract("superlinked/pii-redact", ...)` on 2 texts | `sie_probe2.py` |
| `pii-redact-request.json` | The 2 input texts below, as JSON (added 5 Dec for `witness.sie.recorded`; transcribed from this README, text 0 cannot be checked against the response because it has no entities) | hand |

Inputs to the pii-redact call:
0. `AssertionError: assert 'tests.another_module' not in dict_keys(['sys', 'builtins'])` (public Freezegun C001 line) → no entities
1. `Login failed for jane.doe@example.com from 10.0.0.12, token=abc123` (made-up) → email, IP, unique identifier

Only these two responses are real. Anything else under tests that imitates an SIE
response must be labelled MOCK. Live behaviour must be re-checked on a machine
that can reach SIE before any number is reported.
