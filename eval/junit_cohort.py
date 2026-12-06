"""Deduplicate copied JUnit observations before inference without changing IDs.

B's artifact SHA + original suite timestamp identifies a report/run. Within
that run, the record locator identifies a testcase execution. Different tests
and repeated executions in the SAME report must not be collapsed together.
"""

import argparse
import copy
import hashlib
import json
import re
from pathlib import Path


def provenance_key(row: dict) -> tuple[str, str, str] | None:
    p, metadata = row.get("provenance", {}), row.get("source_metadata", {})
    if p.get("source") != "pytest-junit":
        return None
    sha, timestamp, locator = p.get("artifact_sha256"), metadata.get("testsuite_timestamp"), p.get("record_locator")
    if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)
            and isinstance(timestamp, str) and timestamp.strip()
            and isinstance(locator, str) and locator.strip()):
        return None  # Missing provenance is not proof of duplicate runs.
    return sha, timestamp, locator


def equivalent_payload(row: dict) -> dict:
    value = copy.deepcopy(row)
    value.pop("execution_id", None)
    # A copy's location changes the native ID; the source execution does not.
    value.get("provenance", {}).pop("artifact_uri", None)
    value.get("provenance", {}).pop("artifact_member", None)
    return value


def dedupe(rows: list[dict]) -> tuple[list[int], dict]:
    kept, seen, execution_ids, aliases, incomplete = [], {}, {}, [], []
    for index, row in enumerate(rows):
        identifier = row.get("execution_id")
        if not isinstance(identifier, str) or not identifier:
            raise ValueError("each observation needs its original execution_id")
        if identifier in execution_ids and execution_ids[identifier] != row:
            raise ValueError("conflicting observations share an execution_id")
        execution_ids[identifier] = row
        key = provenance_key(row)
        if key is None:
            kept.append(index)
            incomplete.append(identifier)
            continue
        previous = seen.get(key)
        if previous is None:
            seen[key] = index
            kept.append(index)
        else:
            original = rows[previous]
            if equivalent_payload(original) != equivalent_payload(row):
                raise ValueError("same JUnit run/record has conflicting execution metadata")
            aliases.append(dict(kept_execution_id=original["execution_id"], duplicate_execution_id=identifier,
                                artifact_sha256=key[0], testsuite_timestamp=key[1], record_locator=key[2]))
    return kept, dict(input_observations=len(rows), retained_observations=len(kept),
        duplicate_observations=len(aliases), aliases=aliases, ids_preserved=True,
        incomplete_or_non_junit_provenance=incomplete,
        policy="First observation retained unchanged; report key is hash + suite timestamp; record locator preserves distinct tests/attempts.")


def selected_provenance(rows: list[dict], identifiers: list[str]) -> dict[str, dict]:
    """Validate a scored cohort without silently dropping or renaming any ID."""
    dedupe(rows)  # Validate conflicts across copied source records as well.
    indexed = {r["execution_id"]: r for r in rows}
    seen, selected = {}, {}
    for identifier in identifiers:
        if identifier not in indexed:
            raise ValueError("selected execution_id is absent from the source observations")
        key = provenance_key(indexed[identifier])
        if key is not None:
            if key in seen:
                raise ValueError("scored cohort contains a copied JUnit execution; dedupe before inference and freeze")
            seen[key] = identifier
            selected[identifier] = dict(artifact_sha256=key[0], testsuite_timestamp=key[1], record_locator=key[2])
        else:
            selected[identifier] = {"status": "insufficient provenance; not deduplicated"}
    return selected


def prepare(source: Path, output: Path) -> dict:
    raw = [line for line in source.read_bytes().splitlines(keepends=True) if line.strip()]
    rows = [json.loads(line) for line in raw]
    kept, audit = dedupe(rows)
    output.mkdir(parents=True, exist_ok=False)
    (output/"observations.jsonl").write_bytes(b"".join(raw[i] if raw[i].endswith(b"\n") else raw[i]+b"\n" for i in kept))
    audit.update(input_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                 output_sha256=hashlib.sha256((output/"observations.jsonl").read_bytes()).hexdigest())
    (output/"dedupe-audit.json").write_text(json.dumps(audit, indent=2)+"\n", encoding="utf-8")
    return audit


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--observations", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.observations, args.output)))
