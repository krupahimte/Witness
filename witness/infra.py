"""Person B: the deterministic infrastructure rule that sets `infra_signal`.

Wave 0 stub. Only this rule may set `infra_signal`; a model suggestion never
can. A's verdict engine gives the flag priority and answers `infra` with
escalation and zero reruns, so false positives here hide real bugs.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Sequence

from witness.schemas import FailureRecord

RULE_VERSION = "infra-stub-0"


@dataclass(frozen=True)
class Concurrent:
    """Another failure seen near the same time, used for corroboration."""

    failure_id: str
    repo: str
    test_id: str
    failed_at: datetime
    error_signature: str


@dataclass(frozen=True)
class InfraEvidence:
    """The rule's answer plus everything needed to audit it."""

    signal: bool
    rule_version: str
    reasons: list[str] = field(default_factory=list)
    matched_patterns: list[str] = field(default_factory=list)
    corroborating_ids: list[str] = field(default_factory=list)


def infra_evidence(
    record: FailureRecord, concurrent: Sequence[Concurrent] = ()
) -> InfraEvidence:
    """Decide whether verified infrastructure evidence exists. Stub: never."""
    return InfraEvidence(
        signal=False, rule_version=RULE_VERSION, reasons=["infra rule not implemented"]
    )
