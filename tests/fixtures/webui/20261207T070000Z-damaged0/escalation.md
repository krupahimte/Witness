# Escalation: `tests/test_shop.py::test_total`

**Real failure (regression): do not quarantine.**

- Suspect commits (coverage; suspects, not proven causes): 4 commit(s) in the window; ranked by what the test ran
  1. `e38881359d78` score 1.0: changed `shop.py::total`
  2. `50cc3857792d` score 0.3: changed `shop.py`
  3. `cc00bc2ca5ba` score 0.3: changed `shop.py`
- Reproduction recipe: `recipe.md` in this folder

## Explanation (written by code)

Verdict: regression. Test: tests/test_shop.py::test_total.
Matching failures: 8. Passes: 0.
Commit 50cc3857792d, repeat: 6 failed the same way.
Commit cf3d711f036b, repeat: 4 passed.
Commit 50cc3857792d, isolation: 2 failed the same way.
It looks like a real bug, so Witness will not quarantine it and escalates it instead.

Nothing was posted or changed. A person decides what happens next.
