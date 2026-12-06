# Reproduction recipe: DEMO-case1-regression

- **Test:** `tests/test_shop.py::test_total`
- **Repo:** `witness-demo/synthetic`
- **Failing commit:** `50cc3857792dc2cf5ce0603cdd36017f97e26cad`
- **Last good commit:** `cf3d711f036b719aa2a0a56d13d8bb290412abf0`
- **Verdict:** regression (action: attribute)
- **On the failing commit:** 0 passed, 8 failed the same way as the original

## Original failure

`AssertionError` at `tests/test_shop.py:5`

## Notes

- Run each command with the target repo's own Python environment.
- Witness never runs this text; it is for people to check its claim.

## Steps

### Step 1: repeat on `50cc3857792d`

Seen: failed (matching) 6 of 6. Runs: 06820e36f5754cfe9b4a03f2c0baed8d, e866cc815e3e4a0b9a07b04487274357, 913f34387ddc4cd0b34bfdfdcfa7037c, 6047f1783298412683b04108b1fabbd4, f8c392bd99a2477cb6ecb3299da9440a, ea9128eef35249b6aafadd959d9f0675

```bash
git worktree add --detach /tmp/witness-repro 50cc3857792dc2cf5ce0603cdd36017f97e26cad
cd /tmp/witness-repro
PYTHONPATH=.:src python -m pytest -o addopts= -p no:rerunfailures -p no:flaky -p no:cacheprovider --rootdir=. -p no:randomly tests/test_shop.py::test_total
cd - && git worktree remove --force /tmp/witness-repro
```

### Step 2: repeat on `cf3d711f036b`

Seen: passed 4 of 4. Runs: 53df9c9fce16440d90ec2616ac71c4e4, 5336c614518243689e14021c6cc896c6, c2b4efc88b9e4df980cdc0c5913269d5, f7c7c66c7dab4870bb4656135122eab3

```bash
git worktree add --detach /tmp/witness-repro cf3d711f036b719aa2a0a56d13d8bb290412abf0
cd /tmp/witness-repro
PYTHONPATH=.:src python -m pytest -o addopts= -p no:rerunfailures -p no:flaky -p no:cacheprovider --rootdir=. -p no:randomly tests/test_shop.py::test_total
cd - && git worktree remove --force /tmp/witness-repro
```

### Step 3: isolation on `50cc3857792d`

Seen: failed (matching) 2 of 2. Runs: f91e74bc12b14a78b02f3445096c50ba, f1be7298a0a8407b845a7fd5126aa2f4

```bash
git worktree add --detach /tmp/witness-repro 50cc3857792dc2cf5ce0603cdd36017f97e26cad
cd /tmp/witness-repro
PYTHONPATH=.:src python -m pytest -o addopts= -p no:rerunfailures -p no:flaky -p no:cacheprovider --rootdir=. -p no:randomly tests/test_shop.py::test_total
cd - && git worktree remove --force /tmp/witness-repro
```

## Rerun counts

| Commit | Axis | Passed | Failed (same) | Failed (different) | Failed (not compared) | Skipped | Error | Timeout |
|---|---|---|---|---|---|---|---|---|
| `50cc3857792d` | repeat | 0 | 6 | 0 | 0 | 0 | 0 | 0 |
| `cf3d711f036b` | repeat | 4 | 0 | 0 | 0 | 0 | 0 | 0 |
| `50cc3857792d` | isolation | 0 | 2 | 0 | 0 | 0 | 0 | 0 |
