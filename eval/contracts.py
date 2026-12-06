"""Evaluation-only contracts; do not add answer-key fields to shared schemas.

Inference receives Observation, never Answer. Scoring happens after prediction
files are frozen. Full commit IDs and explicit timestamps prevent ambiguous joins.
"""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, Field, model_validator

from witness.schemas import Contract, FailureRecord, NonEmpty, RunResult

FullSHA = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
VerdictName = Literal["flake", "regression", "infra", "unknown"]
Route = Literal["quarantine", "escalate", "release"]


class HistoricalObservation(Contract):
    """Only reviewed history known before the current failure is eligible."""

    observation_id: NonEmpty
    repo: NonEmpty
    test_id: NonEmpty
    observed_at: AwareDatetime
    verified_at: AwareDatetime
    signature: NonEmpty
    verified_flake: bool


class Observation(Contract):
    record: FailureRecord
    historically_flaky: bool
    history: list[HistoricalObservation] = Field(default_factory=list)
    results: list[RunResult] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        if len(self.record.commit) != 40:
            raise ValueError("evaluation needs a full failing commit SHA")
        if self.record.last_green_commit and len(self.record.last_green_commit) != 40:
            raise ValueError("evaluation needs a full control commit SHA")
        ids = [r.run_id for r in self.results]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate run IDs")
        for result in self.results:
            if (result.failure_id, result.test_id) != (
                self.record.failure_id, self.record.test_id
            ):
                raise ValueError("rerun belongs to another failure or parameter case")
            if result.commit not in (self.record.commit, self.record.last_green_commit):
                raise ValueError("rerun belongs to an unrelated commit")
        history_ids = [h.observation_id for h in self.history]
        if len(history_ids) != len(set(history_ids)):
            raise ValueError("duplicate historical observation IDs")
        return self


class Answer(Contract):
    """PRIVATE: independent adjudication, never supplied to a baseline/model."""

    failure_id: NonEmpty
    repo: NonEmpty
    commit: FullSHA
    test_id: NonEmpty
    truth: Literal["flake", "regression", "infra", "unresolved"]
    origin: Literal["natural", "constructed"]
    prior_flake_verified: bool
    group_id: NonEmpty
    split: Literal["development", "test"]
    review_status: Literal["pending", "verified", "excluded"]
    evidence_ref: NonEmpty
    source_urls: list[NonEmpty] = Field(min_length=1)
    rationale: NonEmpty
    reviewer: NonEmpty | None = None
    cause_id: NonEmpty | None = None
    culprit_commit: FullSHA | None = None

    @model_validator(mode="after")
    def require_review(self) -> Self:
        if self.review_status == "verified" and not self.reviewer:
            raise ValueError("verified answers need an independent reviewer")
        if self.truth == "unresolved" and self.review_status == "verified":
            raise ValueError("unresolved is not a verified cause")
        return self


class Cost(Contract):
    """Null means unmeasured, not free. Replay cost is never fresh inference cost."""

    mode: Literal["fresh", "replay", "policy_only"]
    reruns: int | None = Field(default=None, ge=0)
    worker_compute_s: float | None = Field(default=None, ge=0)
    wall_s: float | None = Field(default=None, ge=0)
    model_calls: int | None = Field(default=None, ge=0)
    cache_hits: int | None = Field(default=None, ge=0)
    spend_inr: float | None = Field(default=None, ge=0)


class Prediction(Contract):
    """Routing is independent of the verdict: an infra release can be unsafe."""

    failure_id: NonEmpty
    method: NonEmpty
    config_id: NonEmpty
    verdict: VerdictName
    action: Route
    evidence: list[NonEmpty] = Field(default_factory=list)
    reason: NonEmpty
    cost: Cost
    ranked_commits: list[FullSHA] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_route(self) -> Self:
        # Do not enforce production safety rules here: the evaluator must retain
        # unsafe/contradictory recommendations in order to count their harm.
        if len(self.evidence) != len(set(self.evidence)):
            raise ValueError("duplicate evidence IDs")
        if len(self.ranked_commits) != len(set(self.ranked_commits)):
            raise ValueError("duplicate suspect commits")
        return self


class PairAnswer(Contract):
    pair_id: NonEmpty
    left_id: NonEmpty
    right_id: NonEmpty
    truth: Literal["same", "different", "unresolved"]
    rationale: NonEmpty
    reviewer: NonEmpty


class PairPrediction(Contract):
    pair_id: NonEmpty
    score: float = Field(ge=0, le=1)
