# C001 saved run (for offline replay)

A saved investigation of the natural Freezegun failure C001
(`spulec/freezegun` at `b46da782`, `tests/test_class_import.py::test_import_after_start`,
failure id `wx-9a9afeddb5d246da954ac09c`). It is used by `scripts/demo.ps1` and
`scripts/demo.sh` through `python -m witness triage --replay`, so the demo runs no
tests and makes no model calls.

What it is:

- The 14 reruns from a **Windows** run of Witness's harness: repeat 6 passed,
  isolation 2 passed, environment 2, shuffled_order 2 and xdist 2 **errored**
  (those axes need Linux; see `docs/README-person-b.md`). The Linux run (20
  reruns, all passed) is not stored here.
- Copied from a local run folder: only `run_results.jsonl` and
  `investigation.json`, which are the files `--replay` reads.
- **Sanitized:** the local user folder in pytest's `rootdir:` lines (10
  occurrences, inside `output_tail`) was replaced with `<HOME>`. Nothing else was
  changed. Replaying the original and the sanitized copy gives the same verdict,
  action and per-axis counts (checked on 2026-12-07).

Replay result: `unknown` / `escalate`, "the original failure was not reproduced".
The cause of C001 is unresolved; it needs two runs in the same Python process,
which none of the five axes does.
