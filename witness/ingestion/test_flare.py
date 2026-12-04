"""Read Test-flare's workflow JSON and preserve reported reproduction counts."""

import hashlib
import json

from .models import Provenance, TestExecutionRecord, observation_id, repository_slug

SOURCE = "test-flare"


def _unique_object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def read_report(
    data: bytes,
    *,
    repository: str,
    artifact_uri: str,
    artifact_member: str | None = None,
    verified_attempt_one_logs: bool = False,
) -> list[TestExecutionRecord]:
    """Set the flag only for exports verified to use the attempt-1 miner."""
    repo = repository_slug(repository)
    digest = hashlib.sha256(data).hexdigest()
    rows = json.loads(data, object_pairs_hook=_unique_object)
    if not isinstance(rows, list):
        raise ValueError("Test-flare JSON must contain a list of workflows")

    attempt = 1 if verified_attempt_one_logs else None
    records = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"workflow {index} must be an object")
        run_id = row.get("run_id")
        reported_attempt = row.get("run_attempt")
        failures = row.get("failed_tests")
        pull_request = row.get("pull_request")
        if type(run_id) is not int or run_id < 1 or not isinstance(failures, dict):
            raise ValueError(f"workflow {index} requires a positive run_id and failed_tests object")
        if reported_attempt is not None and (
            type(reported_attempt) is not int or reported_attempt < 1
        ):
            raise ValueError(f"workflow {index} has an invalid run_attempt")
        if pull_request is not None and not isinstance(pull_request, dict):
            raise ValueError(f"workflow {index} has an invalid pull_request")
        run_metadata = {key: value for key, value in row.items() if key != "failed_tests"}
        commit = (pull_request or {}).get("merge_sha") if verified_attempt_one_logs else None
        for test_id, metadata in failures.items():
            if not test_id.strip() or not isinstance(metadata, dict):
                raise ValueError(f"workflow {index} has an invalid failed test entry")
            for key in ("passes", "failures"):
                count = metadata.get(key)
                if count is not None and (type(count) is not int or count < 0):
                    raise ValueError(f"workflow {index}, test {test_id!r} has an invalid {key}")
            pointer_key = test_id.replace("~", "~0").replace("/", "~1")
            records.append(TestExecutionRecord(
                repository=repo,
                test_id=test_id,
                identity_kind="pytest_node_id",
                outcome="FAIL",
                execution_id=observation_id(SOURCE, repo, run_id, test_id, attempt),
                commit=commit,
                run_id=str(run_id),
                attempt=attempt,
                provenance=Provenance(
                    source=SOURCE, artifact_uri=artifact_uri, artifact_sha256=digest,
                    artifact_member=artifact_member,
                    record_locator=f"/{index}/failed_tests/{pointer_key}",
                    native_identity={"run_id": run_id, "test_id": test_id},
                ),
                source_metadata={"workflow": run_metadata, "failed_test": metadata},
            ))
    return records
