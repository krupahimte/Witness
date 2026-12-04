"""Collect the pinned IDoFT Python catalogue for offline dataset construction.

Run python -m witness.idoft DIRECTORY. Pass --source FILE for offline replay.
The saved CSV includes retrospective annotations and belongs outside inference.
"""

import argparse
import csv
import hashlib
import io
import json
import os
import tempfile
from collections import Counter
from pathlib import Path
from urllib.request import urlopen

REVISION = "3d68ced17a0ae63e48b3a1383662b178d7201d63"
URL = f"https://raw.githubusercontent.com/TestingResearchIllinois/idoft/{REVISION}/py-data.csv"
SHA256 = "a1cf7425cd23096ae653af275fbba6c82d7d72ce5e17bb3db754e46e0e4c3c32"


def collect(directory: Path, source: Path | None = None) -> dict:
    if source is None:
        with urlopen(URL, timeout=30) as response:
            data = response.read()
    else:
        data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("CSV does not match the pinned IDoFT snapshot")

    rows = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    next(rows)  # Header is covered by the snapshot digest.
    repositories = set()
    tests = set()
    categories = Counter()
    for url, sha, selector, category, status, pr, notes in rows:
        repo = url.rstrip("/").casefold()
        repositories.add(repo)
        tests.add((repo, selector))
        categories[category] += 1

    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"idoft-python-{REVISION}.csv"
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as file:
        temporary = Path(file.name)
    try:
        temporary.write_bytes(data)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "source": URL, "sha256": SHA256, "file": str(target),
        "rows": categories.total(), "repositories": len(repositories),
        "test_selectors_by_repo": len(tests), "category_counts": dict(categories),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--source", type=Path)
    args = parser.parse_args()
    print(json.dumps(collect(args.directory, args.source), indent=2))
