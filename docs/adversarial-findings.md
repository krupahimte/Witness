# Adversarial findings (Person B, branch b/adversarial-tests)

Every row comes from a test that was run. Confirmed problems are
`xfail(strict=True)`: when a fix lands the test turns red, and the fixer removes
the marker. Data is MOCK; `fixtures/adversarial/MOCK-pytest92-junit.xml` is real
pytest 9.2.0 output for a synthetic test file (`MOCK-test_real.py.txt`).

Run: `uv run python -m pytest -q -p no:randomly tests/test_b_adversarial_*.py`
(54 passed, 11 xfailed). Full suite: 407 passed, 1 skipped, 11 xfailed.

Files: `M` = `tests/test_b_adversarial_matching.py`, `E` = `..._extraction.py`,
`R` = `..._redaction.py`.

| ID | Risk | Reproduction | Observed | Severity | Decides |
|----|------|--------------|----------|----------|---------|
| FINDING-1 | Same frames, different assertion values | M `test_frame_match_must_not_hide_different_assertion_values`, `test_different_values_must_not_produce_a_quarantine` | **Fixed by A in 5e411fb (D46)** (now normal passing tests): `compare` = `different`, `matching` = [], no `quarantine_pr`. Was: original `assert 3 == 2` (via JUnit -> `extract`) vs rerun `assert 7 == 2` with the same frame: `compare` = `match`; with 1 pass + 2 such reruns, `verdict` = flake, fail_count 2, action `quarantine_pr`. | was: affects metric (can quarantine a real defect) | A |
| FINDING-2 | Message fallback (no frames) | M `test_message_fallback_must_not_hide_different_assertion_values` | **Fixed by A in 5e411fb (D46)** (now a normal passing test): numbers are kept, `compare` = `different`. Was: `normalize_message` turned both into `assert <n> == <n>`: `compare` = `message_match`. | was: affects metric | A |
| FINDING-3 | JUnit `<error>` (setup/teardown) | E `test_cli_records_setup_errors_as_blocked` | `extract()` returns Blocked "outcome is UNKNOWN, not FAIL", but the extraction CLI skips every non-FAIL row, so the 2 real setup/teardown errors appear in neither episodes.jsonl nor blocked.jsonl. | affects metric (errors invisible in counts) | B |
| FINDING-4 | Re-import idempotency | E `test_same_report_copied_to_another_path_is_one_episode` | The same bytes at two paths give 2 execution_ids and 2 episodes, because `artifact_uri` (resolved file path) is in the id. Same path twice is stable and deduplicated. The existing test `test_cli_keeps_multiple_reports_with_identical_bytes` keeps identical bytes on purpose, so this needs a decision. | affects metric (duplicate episodes) | B |
| FINDING-5 | Credentials | R `test_credential_shapes_that_leak[*]`, `test_dict_repr_authorization_is_redacted_through_extraction` | **Fixed in `local-redaction-v2`** (now normal passing tests). Was not redacted: `DB_PASSWORD=`, `?access_token=`, `aws_secret_access_key=` (key after `_` had no `\b`), `Cookie: sessionid=`, `{'Authorization': 'Bearer …'}` (quote after the key); the last reached `log_redacted` and `error_signature` via `extract`. Now: a key may sit next to `_`, a new `cookie` rule redacts `name=value` cookie values, `authorization` allows a quote after the key, and a redacted value stops at whitespace, quotes and `, ; & ) ] }`. Side effect: any `*_token=` / `*_key=` value is redacted, but `f(api_token=<redacted:secret>) == 2` keeps `)` and the comparison. | was: blocks demo if real logs carry these | B |
| FINDING-6 | Base64-ish tokens | R `test_opaque_base64_secret_is_redacted` | An unlabelled base64 secret is kept. Labelled ones (Basic, Bearer, JWT, ghp_) are redacted. | cosmetic / known limit | B |
| FINDING-7 | Values survive redaction | R `test_secret_like_key_keeps_assertion_values`, `test_git_ssh_remote_is_not_an_email` | `assert {'token': 42} == {'token': 41}` becomes `assert {'token': <redacted:secret>} == {'token': <redacted:secret>}` (values lost; `}` kept since `local-redaction-v2`). `git@github.com:org/repo.git` is redacted as an email. Plain operands (`3 == 2`, `2.5`, `0x…`, `token == 3`) survive. | cosmetic | B |
| FINDING-8 | Long logs | E `test_truncated_log_does_not_start_inside_a_marker` | `log_redacted` keeps the last 4000 chars and can start mid-marker (`ted:secret>`). Flag and limit are correct; no secret survives. | cosmetic | B |
| FINDING-9 | Identity | E `test_mapping_without_a_file_part_is_blocked` | A reviewed mapping to `test_x[a::b]` (no file) is accepted, because `"::"` inside the parameter satisfies the single-node check. Mapping to a bare file is blocked. | cosmetic (mapping is human-reviewed) | B |
| FINDING-10 | Chained exceptions | E `test_message_attribute_of_another_exception_is_not_joined_to_the_type` | When the JUnit `message` names an earlier exception, the signature becomes `RuntimeError: FileNotFoundError: missing`. Real pytest 9.2 writes the final exception into `message`, so this affects only other producers. | cosmetic | B |

## Checked and behaving correctly (normal tests)

- Extraction keeps original values: `AssertionError: assert 3 == 2` vs `assert 7 == 2` (M).
- A different exception type at the same location gives `different` (M).
- A real pytest chained exception gives the final `RuntimeError: config failed` at `tests/test_real.py:25` (E).
- pytest 9.2 writes a call failure and a teardown error as two separate `<testcase>` rows. The FAIL row is still promoted (E).
- A naive, empty, missing or unreadable suite timestamp is blocked with a reason. `Z` and `+05:30` are kept exactly. An outer `<testsuites timestamp>` is not borrowed. File mtime is never used: an mtime-set file with no timestamp ends up blocked with "no event time" (E).
- Test-flare rows are always blocked ("no event time", "no exception type or message"), even when the workflow has `created_at`. No time is fabricated. Note: this means Test-flare alone yields no episodes (E).
- Real parametrized ids `[a b]`, `[\xe9☃]` (pytest escapes non-ASCII), `[a::b]` are blocked without a mapping and kept exactly with one (E).
- Blocked rows keep all 5 reasons in order (API and CLI) (E).
- Invalid UTF-8 raises ParseError, and the CLI exits 1 with no output written. Declared latin-1 decodes (E).
- Long messages are cut to 500 chars. Long logs are cut to 4000 with `log_truncated=True`. Secrets are redacted before the cut (E).
- Redacted: JSON `"password"`, `X-Api-Key:`, JSON Bearer JWT, Basic, URL credentials, Windows (`\`, `\\`, `/`) and POSIX/macOS home paths, emails (R).
