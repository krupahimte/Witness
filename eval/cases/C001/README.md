# C001: historical Freezegun module cleanup failure

**Public demonstration case, not a blind held-out case. Pending independent
review; excluded from verified-cause metrics.** No raw logs or answer key are
committed here. `observations.json` contains factual, reviewed-for-publication
execution metadata without local paths or stdout.

## Source and identity

- Repository: https://github.com/spulec/freezegun
- Detection commit: `b46da782a7a051081fd51577749cfc0074db0cc6`
- Exact target: `tests/test_class_import.py::test_import_after_start`
- Documented mechanism/fix: https://github.com/spulec/freezegun/pull/407
- Catalogue: https://github.com/TestingResearchIllinois/idoft/blob/3d68ced17a0ae63e48b3a1383662b178d7201d63/py-data.csv

The test imports `tests.another_module` but does not remove its `sys.modules`
entry. In a second execution in the same Python process, its initial assertion
that the module is absent fails. The upstream cleanup PR adds
`del sys.modules['tests.another_module']` after the test. That source explains a
test-cleanup defect; it is not evidence of a product regression.

## Observed contrast

On Windows 11 / Python 3.11.0, all three clean-process controls passed. All three
two-execution triggers produced **pass, then failure at the documented
assertion**. The trigger uses pytest-repeat's session repetition, so its synthetic
`[1-2]`/`[2-2]` report suffixes identify repeat ordinal, not new product parameter
cases. The capture validates the individual target records and counts.

An earlier attempt passed the identical node twice with `--keep-duplicates`.
Pytest collected it only once, so that attempt was **blocked**, not a successful
trigger. Its three control/trigger attempts remain in the private evidence store.

The target's source contains this assertion (a minimal public symptom excerpt):

```python
assert 'tests.another_module' not in sys.modules.keys()
```

## Replay in a disposable clone

Use a separate environment, not Witness's environment. The executed environment
used the exact versions in `requirements.txt`; no editable install is needed
because pytest imports Freezegun from this pinned checkout.

```powershell
git clone https://github.com/spulec/freezegun.git candidate-freezegun
git -C candidate-freezegun checkout --detach b46da782a7a051081fd51577749cfc0074db0cc6
py -3.11 -m venv candidate-freezegun/.venv
candidate-freezegun/.venv/Scripts/python.exe -m pip install -r eval/cases/C001/requirements.txt
```

From the Witness root, choose **new** external private output folders:

```powershell
uv run python -m eval.pilot --repo ../candidate-freezegun --python ../candidate-freezegun/.venv/Scripts/python.exe --output ../witness-private/C001-new --attempts 3
```

Equivalent commands from the candidate root, in separate processes, with
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` and `PYTHONDONTWRITEBYTECODE=1`:

```text
python -m pytest -vv -o addopts= -p no:randomly -p no:cacheprovider -p pytest_repeat --repeat-scope=session --count=1 tests/test_class_import.py::test_import_after_start --junitxml=<private-control.xml>
python -m pytest -vv -o addopts= -p no:randomly -p no:cacheprovider -p pytest_repeat --repeat-scope=session --count=2 tests/test_class_import.py::test_import_after_start --junitxml=<private-trigger.xml>
```

The capture starts each scenario in a new Python process. Environment timezone
was unchanged/default, not independently measured; one worker and no shuffle
seed were used. The upstream fix has not yet been replayed under matched
conditions, so no fix-comparison result is claimed.

## Handoff to A and B

A's real fresh-worktree repeat adapter was also executed three times against the
same commit and test. Outcomes: pass / pass / pass. Its verdict engine returned
`unknown`, action `escalate`, with “the original failure was not reproduced”.
This is correct for that evidence. Recreating a clean process for each test
removes the very state needed for this non-idempotent failure.

To extend the harness, preserve process state across repeated target executions
as an explicit, verified experiment. Do not treat the passing isolated runs as
proof of flakiness. B can use the redacted original assertion and exact identity;
the full XML/logs remain private pending review. No automatic message is sent.

There is no independent reviewer yet. The private answer row remains pending,
and this example contributes **zero** to the verified FQR denominator.
