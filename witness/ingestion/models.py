"""Historical observations and their source provenance."""

import hashlib
import json
from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, JsonValue, model_validator

from witness.schemas import Contract, NonEmpty

Outcome = Literal["PASS", "FAIL", "SKIP", "UNKNOWN"]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
IdentityKind = Literal["pytest_node_id", "junit"]


class Provenance(Contract):
    source: NonEmpty
    artifact_uri: NonEmpty
    artifact_sha256: Sha256
    artifact_member: NonEmpty | None = None
    record_locator: NonEmpty
    native_identity: dict[str, JsonValue] | None = None


class FailureDetails(Contract):
    message: str | None = None
    traceback: str | None = None
    type: str | None = None


class TestExecutionRecord(Contract):
    repository: NonEmpty
    test_id: NonEmpty
    identity_kind: IdentityKind
    outcome: Outcome
    provenance: Provenance
    execution_id: Sha256
    commit: NonEmpty | None = None
    timestamp: AwareDatetime | None = None
    run_id: NonEmpty | None = None
    attempt: int | None = Field(default=None, ge=1)
    environment: dict[str, JsonValue] | None = None
    execution_order: tuple[NonEmpty, ...] | None = None
    duration_s: float | None = Field(default=None, ge=0)
    failure_details: FailureDetails | None = None
    failure_id: NonEmpty | None = None
    source_metadata: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_failure_link(self) -> Self:
        if self.failure_id is not None and self.outcome != "FAIL":
            raise ValueError("failure_id requires a FAIL observation")
        return self


def observation_id(*parts: str | int | None) -> str:
    """Hash an adapter's source identity without using the observed outcome."""
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def repository_slug(value: str) -> str:
    """Canonical GitHub owner/repo for the two supported adapters."""
    value = value.strip().removeprefix("https://github.com/").rstrip("/")
    parts = value.split("/")
    if len(parts) != 2 or any(
        not part or part in {".", ".."} or not all(
            char.isascii() and (char.isalnum() or char in "._-") for char in part
        )
        for part in parts
    ):
        raise ValueError("repository must be a GitHub owner/repo or HTTPS repository URL")
    return value.lower()


def deduplicate(records: list[TestExecutionRecord]) -> list[TestExecutionRecord]:
    unique: dict[str, TestExecutionRecord] = {}
    for record in records:
        prior = unique.setdefault(record.execution_id, record)
        if prior != record:
            raise ValueError(f"conflicting observations for execution {record.execution_id}")
    return list(unique.values())
