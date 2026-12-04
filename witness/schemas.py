"""The data contracts shared by Person A and Person B.

FailureRecord (B -> A), RunResult (A -> verdict engine and B's eval), Verdict (A).
Change these only through a PR the other person approves.
"""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

# These values later reach git and pytest command lines. Restricting them here
# stops a value such as "--force" from being read as a command option.
Commit = Annotated[str, Field(pattern=r"^[0-9a-f]{4,40}$")]
TestId = Annotated[str, Field(pattern=r"^[^-\s][^\r\n\x00]*$")]
RepoName = Annotated[str, Field(pattern=r"^\w[\w.-]*/\w[\w.-]*$")]
NonEmpty = Annotated[str, Field(min_length=1)]
Probability = Annotated[float, Field(ge=0, le=1)]

Axis = Literal["repeat", "isolation", "shuffled_order", "xdist", "environment"]
Outcome = Literal["passed", "failed", "skipped", "error", "timeout"]


class Contract(BaseModel):
    """Shared settings: no unknown fields, no type guessing, no reassignment."""

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False
    )


class StackFrame(Contract):
    """One step of a code path. Agreed format: repo files only, relative to the
    repo root with '/' separators; qualified symbol where possible."""

    file: NonEmpty
    symbol: NonEmpty
    line: int = Field(ge=1)

    @model_validator(mode="after")
    def check_relative_path(self) -> Self:
        parts = self.file.split("/")
        if "\\" in self.file or self.file.startswith("/") or ":" in parts[0]:
            raise ValueError(f"file must be relative to the repo root: {self.file!r}")
        if ".." in parts:
            raise ValueError(f"file must stay inside the repo: {self.file!r}")
        return self


class FailureSignature(Contract):
    """How a test failed: exception type, first message line, code path.

    frames run from the outermost call to the line that raised.
    """

    error_type: NonEmpty
    message: str
    frames: list[StackFrame] = Field(default_factory=list)


class FailureRecord(Contract):
    """One observed failure episode for a test.

    error_signature describes the original failure. Confirming reproduction
    requires matching rerun evidence against that failure. History and model
    fields carry triage inputs only, and model fields may be None.
    """

    failure_id: NonEmpty
    repo: RepoName
    commit: Commit
    last_green_commit: Commit | None = None
    failed_at: AwareDatetime  # history must come from before this moment
    test_id: TestId
    error_signature: NonEmpty
    error_type: NonEmpty | None = None  # exact exception class, if known
    stack_frames: list[StackFrame] = Field(default_factory=list)
    log_redacted: str

    cluster_id: int | None = None
    similar_past: list[NonEmpty] = Field(default_factory=list)
    category_guess: str | None = None
    category_conf: Probability | None = None
    decide: Literal["needs_reruns", "infra", "existing_quarantine"] | None = None
    decide_conf: Probability | None = None
    infra_signal: bool


class RunResult(Contract):
    """One pytest execution, described from the target test's point of view.

    exit_status belongs to the whole pytest process; outcome belongs to the
    target test. They can differ: a skipped test exits 0, and a failing
    neighbour makes the process exit 1 while the target test passes.
    """

    run_id: NonEmpty
    failure_id: NonEmpty
    commit: Commit
    test_id: TestId
    axis: Axis
    attempt: int = Field(ge=1)
    seed: int | None = None
    order: list[TestId] = Field(default_factory=list)
    workers: int = Field(default=1, ge=1)
    env: dict[str, str] = Field(default_factory=dict)
    outcome: Outcome
    exit_status: int | None = None
    duration_s: float = Field(ge=0)
    output_tail: str
    failure_signature: FailureSignature | None = None  # only when outcome is failed

    @model_validator(mode="after")
    def check_outcome_matches_exit(self) -> Self:
        if self.failure_signature is not None and self.outcome != "failed":
            raise ValueError("only a failed run has a failure_signature")
        if self.outcome == "timeout" and self.exit_status is not None:
            raise ValueError("a timeout has no exit_status")
        if self.outcome in ("passed", "failed", "skipped") and self.exit_status is None:
            raise ValueError(f"outcome {self.outcome!r} needs an exit_status")
        if self.outcome == "failed" and self.exit_status == 0:
            raise ValueError("a failed test cannot come from exit_status 0")
        return self


class Suspect(Contract):
    """A commit that might be responsible. A suspect is not a proven cause."""

    commit: Commit
    symbol: NonEmpty
    score: float


class Verdict(Contract):
    """The engine's answer. evidence holds RunResult.run_id values.

    fail_count counts only failures that match the original failure.
    """

    failure_id: NonEmpty
    verdict: Literal["flake", "infra", "regression", "unknown"]
    evidence: list[NonEmpty] = Field(default_factory=list)
    pass_count: int = Field(ge=0)
    fail_count: int = Field(ge=0)
    missing_evidence: NonEmpty | None = None
    suspects: list[Suspect] | None = None
    action: Literal["quarantine_pr", "attribute", "escalate"]

    @model_validator(mode="after")
    def check_safety_rules(self) -> Self:
        if self.verdict in ("flake", "regression") and not self.evidence:
            raise ValueError(f"{self.verdict} needs evidence")
        if self.verdict == "flake" and (self.fail_count < 2 or self.pass_count < 1):
            raise ValueError("flake needs 2 matching failures and a pass")
        if self.verdict == "unknown" and self.missing_evidence is None:
            raise ValueError("unknown must name the missing evidence")
        if self.action == "quarantine_pr" and self.verdict != "flake":
            raise ValueError("only a flake can be quarantined")
        return self
