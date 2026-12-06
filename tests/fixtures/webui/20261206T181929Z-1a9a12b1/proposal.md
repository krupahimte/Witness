# Quarantine proposal: `tests/test_cache.py::test_cache_is_warm`

**Draft. Nothing has been changed.** A person must approve this; Witness has not opened a pull request (Step 13 does that after approval).

- Verdict: **flake**, from 6 runs of evidence (2 matching failures, 3 passes)
- Proposed marker: `@pytest.mark.quarantined(until="2026-12-20", issue=...)`
- Expires: 2026-12-20
- Owner: to be assigned by the approver
- Reproduction recipe: `recipe.md` in this folder

## Explanation (written by code)

Verdict: flake. Test: tests/test_cache.py::test_cache_is_warm.
Matching failures: 2. Passes: 3.
Commit 50cc3857792d, repeat: 3 passed, 2 failed the same way.
Commit cf3d711f036b, repeat: 1 passed, 1 failed the same way.
Witness proposes quarantining the test with an expiry date; a person must approve it.
