"""Read pytest JUnit XML reports as individual observations."""

import hashlib
import json
from xml.etree import ElementTree as ET

from .models import (
    FailureDetails,
    Outcome,
    Provenance,
    TestExecutionRecord,
    observation_id,
    repository_slug,
)

SOURCE = "pytest-junit"
STATUSES: dict[str, Outcome] = {
    "failure": "FAIL", "skipped": "SKIP", "error": "UNKNOWN",
}


class _ReportTree(ET.TreeBuilder):
    def doctype(self, name: str, public_id: str | None, system_id: str | None) -> None:
        raise ValueError("JUnit reports must not contain a document type declaration")


def read_report(
    data: bytes,
    *,
    repository: str,
    artifact_uri: str,
    artifact_member: str | None = None,
    commit: str | None = None,
    run_id: str | None = None,
    attempt: int | None = None,
) -> list[TestExecutionRecord]:
    repo = repository_slug(repository)
    digest = hashlib.sha256(data).hexdigest()
    root = ET.fromstring(data, parser=ET.XMLParser(target=_ReportTree()))
    if root.tag not in {"testsuite", "testsuites"}:
        raise ValueError(f"expected JUnit testsuite or testsuites, got {root.tag!r}")

    suite_of = {
        child: parent for parent in root.iter() if parent.tag == "testsuite"
        for child in parent
    }
    records = []
    for index, case in enumerate(root.iter("testcase"), start=1):
        suite = suite_of.get(case)
        name = case.get("name")
        if not name or not name.strip():
            raise ValueError(f"testcase {index} is missing its name")
        status_elements = [child for child in case if child.tag in STATUSES]
        if len(status_elements) > 1:
            raise ValueError(f"testcase {index} has multiple terminal status elements")
        status = status_elements[0] if status_elements else None
        outcome: Outcome = "PASS"
        raw_status = "no-status-element"
        details = None
        if status is not None:
            raw_status = status.tag
            outcome = STATUSES[status.tag]
            if status.tag in {"failure", "error"}:
                details = FailureDetails(
                    message=status.get("message"),
                    traceback="".join(status.itertext()) or None,
                    type=status.get("type"),
                )
        elif (
            any(child.tag not in {"properties", "system-out", "system-err"} for child in case)
            or case.get("status") not in {None, "", "run", "passed"}
            or case.get("result") not in {None, "", "completed", "passed"}
        ):
            raw_status = "unrecognized-status"
            outcome = "UNKNOWN"

        node_id = case.get("nodeid")
        junit_id = json.dumps([case.get("file"), case.get("classname"), name], ensure_ascii=False)
        locator = f"testcase[{index}]"
        records.append(TestExecutionRecord(
            repository=repo,
            test_id=node_id or junit_id,
            identity_kind="pytest_node_id" if node_id else "junit",
            outcome=outcome,
            execution_id=observation_id(
                SOURCE, repo, artifact_uri, artifact_member, digest, run_id, attempt, locator
            ),
            commit=commit,
            run_id=run_id,
            attempt=attempt,
            duration_s=float(case.attrib["time"]) if "time" in case.attrib else None,
            failure_details=details,
            provenance=Provenance(
                source=SOURCE, artifact_uri=artifact_uri, artifact_sha256=digest,
                artifact_member=artifact_member, record_locator=locator,
                native_identity=dict(case.attrib),
            ),
            source_metadata={
                "xml_status": raw_status,
                "xml_status_attributes": dict(status.attrib) if status is not None else None,
                "xml_child_tags": [child.tag for child in case],
                # Session start of the enclosing suite, not this test's own time.
                "testsuite_timestamp": suite.get("timestamp") if suite is not None else None,
            },
        ))
    return records
