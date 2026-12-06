# Reproduction recipe: DEMO-case2-flake

- **Test:** `tests/test_cache.py::test_cache_is_warm`
- **Repo:** `witness-demo/synthetic`
- **Failing commit:** `50cc3857792dc2cf5ce0603cdd36017f97e26cad`
- **Last good commit:** `cf3d711f036b719aa2a0a56d13d8bb290412abf0`
- **Verdict:** flake (action: quarantine_pr)
- **On the failing commit:** 3 passed, 2 failed the same way as the original

## Original failure

`AssertionError` at `tests/test_cache.py:5`

## Notes

- Run each command with the target repo's own Python environment.
- Witness never runs this text; it is for people to check its claim.

## Steps

### Step 1: repeat on `50cc3857792d`

Seen: passed 3 of 5, failed (matching) 2 of 5. Runs: ad06b43abbdc48018db711e3c43258e6, 43594bcd5d7842498dbbfbb35a19f2f5, 3517987a283342889edcdc4c3dc343a8, 9d1073aabf3e428cb103c2d37716283b, 0006e1c87e3b4e6babf5039a032ff303

```bash
git worktree add --detach /tmp/witness-repro 50cc3857792dc2cf5ce0603cdd36017f97e26cad
cd /tmp/witness-repro
PYTHONPATH=.:src python -m pytest -o addopts= -p no:rerunfailures -p no:flaky -p no:cacheprovider --rootdir=. -p no:randomly tests/test_cache.py::test_cache_is_warm
cd - && git worktree remove --force /tmp/witness-repro
```

### Step 2: repeat on `cf3d711f036b`

Seen: failed (matching) 1 of 1. Runs: f59654eeca6f4c5dbaf96aec1cb0982a

```bash
git worktree add --detach /tmp/witness-repro cf3d711f036b719aa2a0a56d13d8bb290412abf0
cd /tmp/witness-repro
PYTHONPATH=.:src python -m pytest -o addopts= -p no:rerunfailures -p no:flaky -p no:cacheprovider --rootdir=. -p no:randomly tests/test_cache.py::test_cache_is_warm
cd - && git worktree remove --force /tmp/witness-repro
```

## Rerun counts

| Commit | Axis | Passed | Failed (same) | Failed (different) | Failed (not compared) | Skipped | Error | Timeout |
|---|---|---|---|---|---|---|---|---|
| `50cc3857792d` | repeat | 3 | 2 | 0 | 0 | 0 | 0 | 0 |
| `cf3d711f036b` | repeat | 1 | 1 | 0 | 0 | 0 | 0 | 0 |
